#!/usr/bin/env python3
"""
tools/shadow/seq_feed.py -- R17-SHADOW-FEEDCLOCK: a block-arrival clock
driven by the FREE public Arbitrum sequencer feed
(wss://feed.mainnet.chain.robinhood.com/), used as a drop-in replacement for
subscribing to Chainstack's `newHeads` WS topic purely to keep
tools/shadow/pipeline.py's BlockLocalTimeTable dense (see pipeline.py's
BlockLocalTimeTable docstring / tools/shadow/runner.py's on_new_head wiring).

WHY: Chainstack's free plan bills 1 RU per WS push, on EITHER subscription
(`logs` or `newHeads`) -- there is no free discrimination between them. RH
produces ~9.92 blocks/s 24/7, so a `newHeads` subscription alone costs
~9.92 * 3600 ~= 35,700-36,000 RU/hour, every hour, forever, purely to learn
"a block just landed" -- this process never reads any other newHeads field.
The RH sequencer feed publishes that same event for free, with NO Chainstack
RU cost, and (per the Ohio-VPS feed-vs-Chainstack-WS timing probe recorded
in ~/r14_artifacts/feedlat/ on U26D, 2026-09-25: Chainstack WS `logs` arrive
p50 11ms / p90 25ms AFTER this feed for the same block) at soft-finality --
BEFORE Chainstack's own push reaches this process. Switching
BlockLocalTimeTable's block-arrival source to this feed therefore does not
just save RU, it also makes estimate_submit_block()'s block-boundary
estimate earlier/more precise, never worse.

MESSAGE FORMAT (real captured frames -- see tools/fixtures/seqfeed/, captured
2026-09-26T07:14:20Z from this feed on the Ohio VPS, used verbatim by
tools/test_shadow_seq_feed.py):
    {"version": 1, "messages": [
        {"sequenceNumber": <int>, "message": {"message": {"header": {
            "kind": <int>, "sender": "0x...", "blockNumber": <int>,
            "timestamp": <int, unix sec>, "requestId": null, "baseFeeL1": <int>
        }, "l2Msg": "<base64, undecoded -- this module never reads it>"}}}
    ]} -- messages[] is (observed) always length 1 per WS text frame in this
    capture, but this module iterates it in case the feed ever batches.

BLOCK NUMBER: messages[].sequenceNumber IS the real RH L2 block number
(SEQUENCE_TO_BLOCK_OFFSET == 0), NOT
messages[].message.message.header.blockNumber -- see that constant's
docstring for the evidence trail. header.blockNumber is a separate, much
smaller, internal field this module does not use for anything.

Split the same way as tools/shadow/ws_feed.py's WsFeedRunner on purpose:
_handle_frame() is pure (no I/O, no sleeps) and fully unit-testable against
recorded frames; run_forever() is the thin asyncio driver around it, with
websockets imported lazily so importing this module for its pure pieces
never requires the dependency installed.

R18-C6 (2026-09-27, audit M4 "seq_feed offset evidence is only second-level,
+/-1 block indistinguishable"): this module now ALSO supports decoding each
message's l2Msg (base64 Nitro BroadcastFeedMessage payload) into its
contained L2 transaction(s) and computing each one's real tx hash
(keccak256 of the raw signed-tx bytes), and cross-checking those hashes
against Chainstack `logs` (blockNumber, transactionHash) via OffsetChecker
below to verify SEQUENCE_TO_BLOCK_OFFSET per-transaction, not just per-second.
This is strictly additive and opt-in: SeqFeedClient only decodes l2Msg when
constructed with on_tx_hashes set, so the pre-existing "pure count-and-
forward, never decodes l2Msg" hot path is unchanged by default.

# R20-FEEDOBS: L2 message kinds (Nitro arbos/l2message.go numbering; see
# https://github.com/OffchainLabs/nitro's arbos/l2message.go for the reference
# implementation this decoder mirrors):
#     0 = unsigned user tx (UnsignedUserTx), 1 = contract tx (ContractTx),
#     2 = non-mutating call (NonmutatingCall),
#     3 = batch (Batch; nested L2 messages, each framed as an 8-byte-big-endian
#         length prefix followed by that many bytes -- see
#         BytestringFromReader in Nitro source),
#     4 = signed tx (SignedTx; the remaining bytes, after this 1-byte kind, ARE the raw
#         transaction encoding exactly as broadcast/RLP-decoded elsewhere --
#         legacy RLP-list bytes, or EIP-2718 typebyte+RLP for typed txs -- so
#         tx_hash = keccak256(those raw bytes), the same rule used everywhere
#         else a raw tx's hash is computed),
#     5 = (reserved / unused in modern Nitro),
#     6 = heartbeat (Heartbeat; deprecated, carries no tx),
#     7 = signed-compressed-tx (SignedCompressedTx; brotli-compressed batch;
#         NOT decoded here -- brotli is not among this repo's deps and decompressing
#         wrongly would risk fabricating a tx hash from partially-wrong bytes,
#         which is worse than reporting "unsupported").
# Only kinds 3 (recursed) and 4 (hashed) are decoded into tx hashes; every
# other kind actually encountered is counted in the decode result's
# `unsupported_kinds`, never silently dropped.
"""
from __future__ import annotations

import asyncio
import base64
import inspect
import json
import queue
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Union

from tools.shadow.loop_lag import yield_to_loop  # R20-LOOPSTALL

FEED_URL = "wss://feed.mainnet.chain.robinhood.com/"
FEED_CLIENT_VERSION = "2"  # value sent in the Arbitrum-Feed-Client-Version header
EXPECTED_MESSAGE_VERSION = 1  # value expected in each frame's top-level "version" field

# R17-SHADOW-FEEDCLOCK: real_l2_block_number = sequenceNumber + SEQUENCE_TO_BLOCK_OFFSET.
#
# Evidence (two independent real-data sources; neither is synthetic, and this
# constant is deliberately NOT re-derived by a live archive-RPC call every
# run -- free-tier Chainstack refuses non-"latest" eth_getBlockByNumber with
# a -32002 "Archive... not available on your current plan" error, confirmed
# directly while preparing this module, so any offset re-derivation has to
# go through an archive-capable provider (Alchemy was used below), not the
# provider this runner otherwise talks to):
#
#  1. ~/r14_artifacts/feedlat/RH_FEED_LATENCY_R15_CORRECTION.json (U26D,
#     2026-09-25): content-based calibration matching feed
#     header.timestamp (seconds) against REAL Alchemy
#     eth_getBlockByNumber(sequenceNumber + d).timestamp for a sample of 28
#     clean-window blocks, ranked by exact-second match rate across a +/-40
#     integer offset search. offset=0 matched 28/28 (100%); the next-best
#     candidate (offset=+1) matched only 27/30 (90%); every other candidate
#     was markedly worse (see that file's "candidate_results_ranked").
#  2. This task's own live sanity check (2026-09-26, Ohio VPS): a freshly
#     captured feed frame's sequenceNumber (72,896,474, see
#     tools/fixtures/seqfeed/capture_meta.json) sat ~674 blocks behind the
#     SAME chain's live eth_blockNumber (72,897,148, queried via
#     eth_blockNumber -- not an archive call) a short time later --
#     consistent with sequenceNumber tracking the real, current L2 block
#     number, and inconsistent by ~46.8 MILLION with treating that same
#     frame's own header.blockNumber (26,060,062 at that moment) as a block
#     number at all.
SEQUENCE_TO_BLOCK_OFFSET = 0


# ---------------------------------------------------------------------------
# R18-C6: l2Msg decode (Nitro BroadcastFeedMessage -> tx hashes)
# ---------------------------------------------------------------------------

# R20-FEEDOBS: Nitro arbos L2MessageKind byte values (Nitro source arbos/l2message.go:
# UnsignedUserTx=0, ContractTx=1, NonmutatingCall=2, Batch=3, SignedTx=4,
# 5 is reserved, Heartbeat=6 (deprecated), SignedCompressedTx=7).
L2_MSG_KIND_UNSIGNED_USER_TX = 0
L2_MSG_KIND_CONTRACT_TX = 1
L2_MSG_KIND_NONMUTATING_CALL = 2
L2_MSG_KIND_BATCH = 3
L2_MSG_KIND_SIGNED_TX = 4
# 5 is reserved in Nitro arbos
L2_MSG_KIND_HEARTBEAT = 6
L2_MSG_KIND_SIGNED_COMPRESSED_TX = 7

_MAX_BATCH_NESTING_DEPTH = 16  # matches Nitro's own MaxL2MessageSize-style recursion guard intent


def _keccak256(data: bytes) -> bytes:
    """Real keccak256 (NOT sha3/NIST-SHA3) -- this repo already depends on
    pycryptodome for exactly this (see tools/v2_fee_infer.py,
    tools/exec_verify_v4.py, tools/radar_full_scanner.py, etc, all of which
    import Crypto.Hash.keccak the same way)."""
    from Crypto.Hash import keccak  # local import: keep seq_feed importable

    k = keccak.new(digest_bits=256)
    k.update(data)
    return k.digest()


@dataclass
class L2MessageDecodeResult:
    """Result of decoding one message's l2Msg payload. Pure data, no I/O."""

    tx_hashes: List[str] = field(default_factory=list)  # "0x"-prefixed, lowercase, in encounter order
    kind_counts: Dict[int, int] = field(default_factory=dict)  # every kind byte seen, incl. nested batch segments
    unsupported_kinds: Dict[int, int] = field(default_factory=dict)  # kinds seen but NOT turned into a tx hash
    decode_error: Optional[str] = None  # set (and tx_hashes/kind_counts reflect only the prefix decoded so far) on malformed input

    @property
    def ok(self) -> bool:
        return self.decode_error is None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "tx_hashes": list(self.tx_hashes),
            "kind_counts": dict(self.kind_counts),
            "unsupported_kinds": dict(self.unsupported_kinds),
            "decode_error": self.decode_error,
        }


def _decode_l2_message_bytes(
    raw: bytes,
    kind_counts: Dict[int, int],
    unsupported_kinds: Dict[int, int],
    depth: int = 0,
) -> List[bytes]:
    """Recursively decodes one Nitro L2 message's raw bytes (kind byte +
    payload) into a list of raw signed-tx byte strings (kind 4 leaves,
    reached directly or nested inside kind-3 batches). Raises ValueError on
    any structurally malformed input -- callers (decode_l2_msg_tx_hashes)
    turn that into `decode_error` rather than propagating."""
    if not raw:
        raise ValueError("empty L2 message (no kind byte)")
    if depth > _MAX_BATCH_NESTING_DEPTH:
        raise ValueError(f"batch nesting exceeded max depth {_MAX_BATCH_NESTING_DEPTH}")

    kind = raw[0]
    kind_counts[kind] = kind_counts.get(kind, 0) + 1

    if kind == L2_MSG_KIND_BATCH:
        body = raw[1:]
        tx_list: List[bytes] = []
        offset = 0
        while offset < len(body):
            if offset + 8 > len(body):
                raise ValueError("truncated batch: dangling bytes shorter than an 8-byte length prefix")
            length = int.from_bytes(body[offset : offset + 8], "big")
            offset += 8
            if offset + length > len(body):
                raise ValueError(
                    f"truncated batch: segment declares length {length} but only "
                    f"{len(body) - offset} bytes remain"
                )
            segment = body[offset : offset + length]
            offset += length
            tx_list.extend(_decode_l2_message_bytes(segment, kind_counts, unsupported_kinds, depth + 1))
        return tx_list

    if kind == L2_MSG_KIND_SIGNED_TX:
        raw_tx_bytes = raw[1:]
        if not raw_tx_bytes:
            raise ValueError("signed-tx L2 message has no tx bytes after the kind byte")
        return [raw_tx_bytes]

    # Kinds 0, 1, 2, 5, 6, and anything else observed: not decoded into a tx
    # hash (see module docstring for why -- notably kind 6 needs brotli,
    # which this repo does not depend on, and guessing would risk a
    # fabricated hash over wrongly-decompressed bytes).
    unsupported_kinds[kind] = unsupported_kinds.get(kind, 0) + 1
    return []


def decode_l2_msg_tx_hashes(l2msg_b64: str) -> L2MessageDecodeResult:
    """Decodes one message's base64 l2Msg field into its contained
    transaction hash(es). Pure, zero-I/O, deterministic. Never raises --
    malformed input is reported via the result's `decode_error` field so a
    caller streaming a live feed can count decode failures without crashing."""
    from tools.shadow.fastpath import is_rust_fastpath_enabled
    if is_rust_fastpath_enabled():
        import rh_fastpath
        tx_hashes, kind_counts, unsupported_kinds, decode_error = rh_fastpath.decode_l2_msg_tx_hashes(l2msg_b64)
        return L2MessageDecodeResult(
            tx_hashes=tx_hashes, kind_counts=kind_counts, unsupported_kinds=unsupported_kinds, decode_error=decode_error
        )

    kind_counts: Dict[int, int] = {}
    unsupported_kinds: Dict[int, int] = {}
    try:
        raw = base64.b64decode(l2msg_b64, validate=False)
        tx_byte_list = _decode_l2_message_bytes(raw, kind_counts, unsupported_kinds)
        tx_hashes = ["0x" + _keccak256(tx_bytes).hex() for tx_bytes in tx_byte_list]
        return L2MessageDecodeResult(
            tx_hashes=tx_hashes, kind_counts=kind_counts, unsupported_kinds=unsupported_kinds, decode_error=None
        )
    except Exception as ex:  # noqa: BLE001 -- deliberately broad, see docstring
        return L2MessageDecodeResult(
            tx_hashes=[], kind_counts=kind_counts, unsupported_kinds=unsupported_kinds, decode_error=repr(ex)
        )


def _classify_l2msg_decode_error(error_str: str) -> str:
    """R20-FEEDOBS: bounded error classification for l2Msg decode failures."""
    err_lower = error_str.lower()
    if "empty l2 message" in err_lower:
        return "empty_l2_message"
    if "batch nesting exceeded max depth" in err_lower:
        return "batch_depth_exceeded"
    if "truncated batch" in err_lower:
        return "truncated_batch"
    if "signed-tx l2 message has no tx bytes" in err_lower:
        return "empty_signed_tx"
    if "base64" in err_lower or "incorrect padding" in err_lower or "binascii" in err_lower:
        return "base64_decode_error"
    return error_str[:40].strip()


class FeedFrameRecorder:
    """R20-FEEDOBS: Background buffered writer recording raw WS feed text frames
    to a JSONL file without blocking the event loop.
    Enforces record_feed_max_mb disk budget. Recording stops cleanly once
    the budget is reached."""

    def __init__(self, path: Union[Path, str], max_mb: float = 2048.0, queue_maxsize: int = 10000) -> None:
        self.path = Path(path)
        self.max_bytes = int(max_mb * 1024 * 1024)
        self.bytes_written = 0
        self.frames_recorded = 0
        self.frames_dropped_size_limit = 0
        self.frames_dropped_queue_full = 0
        self.size_limit_hit = False
        self._stopped = False
        self._queue: queue.Queue = queue.Queue(maxsize=queue_maxsize)
        self._shutdown_sentinel = object()

        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.path, "a", encoding="utf-8")
        try:
            self.bytes_written = self.path.stat().st_size
        except Exception:
            self.bytes_written = 0

        self._thread = threading.Thread(target=self._worker_loop, name="feed-frame-recorder", daemon=True)
        self._thread.start()

    def record_frame(self, raw: str, recv_mono_ns: Optional[int] = None, recv_utc: Optional[str] = None) -> None:
        """Called synchronously from frame receive path. Non-blocking."""
        if self._stopped or self.size_limit_hit:
            self.frames_dropped_size_limit += 1
            return
        if recv_mono_ns is None:
            recv_mono_ns = time.monotonic_ns()
        if recv_utc is None:
            recv_utc = datetime.now(timezone.utc).isoformat()

        item = (raw, recv_mono_ns, recv_utc)
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            self.frames_dropped_queue_full += 1

    def _worker_loop(self) -> None:
        while True:
            try:
                item = self._queue.get()
                if item is self._shutdown_sentinel:
                    self._queue.task_done()
                    break

                raw, recv_mono_ns, recv_utc = item
                if not self.size_limit_hit:
                    record = {
                        "recv_utc": recv_utc,
                        "recv_mono_ns": recv_mono_ns,
                        "raw": raw,
                    }
                    encoded = json.dumps(record, ensure_ascii=False) + "\n"
                    line_bytes = len(encoded.encode("utf-8"))
                    if self.bytes_written + line_bytes > self.max_bytes:
                        self.size_limit_hit = True
                        self.frames_dropped_size_limit += 1
                    else:
                        self._fh.write(encoded)
                        self.bytes_written += line_bytes
                        self.frames_recorded += 1
                else:
                    self.frames_dropped_size_limit += 1
                self._queue.task_done()
            except Exception:
                pass

    def flush(self) -> None:
        try:
            if not self._fh.closed:
                self._fh.flush()
        except Exception:
            pass

    def close(self) -> None:
        self._stopped = True
        try:
            self._queue.put(self._shutdown_sentinel, timeout=1.0)
            self._thread.join(timeout=3.0)
        except Exception:
            pass
        finally:
            try:
                if not self._fh.closed:
                    self._fh.flush()
                    self._fh.close()
            except Exception:
                pass

    def stats(self) -> Dict[str, Any]:
        return {
            "path": str(self.path),
            "bytes_written": self.bytes_written,
            "max_bytes": self.max_bytes,
            "frames_recorded": self.frames_recorded,
            "frames_written": self.frames_recorded,
            "size_limit_hit": self.size_limit_hit,
            "stopped_at_cap": self.size_limit_hit,
            "frames_dropped_size_limit": self.frames_dropped_size_limit,
            "frames_dropped_queue_full": self.frames_dropped_queue_full,
        }



# ---------------------------------------------------------------------------
# R18-C6: block-offset cross-check (feed tx hashes vs. Chainstack logs)
# ---------------------------------------------------------------------------


class OffsetChecker:
    """
    Cross-checks the RH sequencer feed's l2Msg-derived tx hashes against
    Chainstack `logs` (blockNumber, transactionHash) to verify
    `block_number == sequence_number + SEQUENCE_TO_BLOCK_OFFSET` per
    TRANSACTION, closing audit M4 (prior offset evidence was only
    second-level timestamp matching, unable to distinguish a +/-1 block
    error).

    Zero RPC, zero I/O beyond optionally appending to a JSONL file the
    caller names: this class only ever consumes tx hashes/sequence numbers
    a caller already decoded (record_feed) and log dicts a caller already
    received from its existing `logs` subscription (record_log). It never
    fetches anything itself.

    Feed-side and log-side records can arrive in either order (in practice
    the feed is expected to lead Chainstack's logs push, per this module's
    docstring, but nothing here assumes that) -- each record_* call tries to
    complete a match against whichever side is still pending for that tx
    hash, and emits (appends to the JSONL file, if configured, and updates
    matched/mismatched counters) as soon as both sides are present. A tx
    hash that never gets its other side, up to `max_pending` per side, is
    evicted oldest-first and counted under unmatched_feed/unmatched_log
    rather than held forever.
    """

    def __init__(
        self,
        jsonl_path: Optional[Union[str, "Path"]] = None,
        mismatch_alert_threshold: float = 0.01,
        max_pending: int = 20_000,
        max_in_memory_records: int = 1000,
    ) -> None:
        self.jsonl_path = Path(jsonl_path) if jsonl_path is not None else None
        self.mismatch_alert_threshold = mismatch_alert_threshold
        self.max_pending = max_pending
        self._feed_pending: Dict[str, int] = {}  # tx_hash -> sequenceNumber, insertion-ordered
        self._log_pending: Dict[str, int] = {}  # tx_hash -> blockNumber, insertion-ordered
        self.matched = 0
        self.mismatched = 0
        self.unmatched_feed = 0
        self.unmatched_log = 0
        # R18-C6 Q1 fix: a long-running (e.g. multi-hour Ohio) process must
        # not grow this list without bound -- the JSONL file (below) is the
        # durable, complete record; this in-memory deque is only a rolling
        # "last N for a quick look" convenience, capped at
        # max_in_memory_records (default 1000). Every emitted record is
        # still counted in matched/mismatched/observed_offset_histogram
        # regardless of whether it's still in this deque.
        self.records: "deque[Dict[str, Any]]" = deque(maxlen=max_in_memory_records)
        # Histogram of every emitted record's observed_offset (block_number -
        # sequence_number), keyed by that integer -- NOT bounded by
        # max_in_memory_records, so a long run's summary()/offset histogram
        # stays complete even once `records` has started dropping old
        # entries.
        self.observed_offset_histogram: Dict[int, int] = {}

    def record_feed(self, sequence_number: int, tx_hashes: Iterable[str]) -> List[Dict[str, Any]]:
        """Call once per feed message with its decoded tx hashes (see
        decode_l2_msg_tx_hashes). Returns any records this call completed."""
        emitted: List[Dict[str, Any]] = []
        for raw_hash in tx_hashes:
            tx_hash = raw_hash.lower()
            block_number = self._log_pending.pop(tx_hash, None)
            if block_number is not None:
                emitted.append(self._emit(tx_hash, sequence_number, block_number))
            else:
                self._feed_pending[tx_hash] = sequence_number
        self._evict_stale()
        return emitted

    def record_log(self, block_number: int, tx_hash: str) -> Optional[Dict[str, Any]]:
        """Call once per closing/observed log with its real blockNumber and
        transactionHash. Returns the completed record, if this call matched
        an already-recorded feed tx hash, else None (recorded as pending)."""
        tx_hash = tx_hash.lower()
        sequence_number = self._feed_pending.pop(tx_hash, None)
        record = None
        if sequence_number is not None:
            record = self._emit(tx_hash, sequence_number, block_number)
        else:
            self._log_pending[tx_hash] = block_number
        self._evict_stale()
        return record

    def _emit(self, tx_hash: str, sequence_number: int, block_number: int) -> Dict[str, Any]:
        expected_block_number = sequence_number + SEQUENCE_TO_BLOCK_OFFSET
        matched = block_number == expected_block_number
        observed_offset = block_number - sequence_number
        if matched:
            self.matched += 1
        else:
            self.mismatched += 1
        self.observed_offset_histogram[observed_offset] = self.observed_offset_histogram.get(observed_offset, 0) + 1
        record = {
            "tx_hash": tx_hash,
            "sequence_number": sequence_number,
            "block_number": block_number,
            "expected_block_number": expected_block_number,
            "observed_offset": observed_offset,
            "matched": matched,
        }
        self.records.append(record)  # bounded deque -- see __init__ (max_in_memory_records)
        if self.jsonl_path is not None:
            self.jsonl_path.parent.mkdir(parents=True, exist_ok=True)
            with self.jsonl_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, sort_keys=True) + "\n")
        return record

    def _evict_stale(self) -> None:
        while len(self._feed_pending) > self.max_pending:
            self._feed_pending.pop(next(iter(self._feed_pending)))
            self.unmatched_feed += 1
        while len(self._log_pending) > self.max_pending:
            self._log_pending.pop(next(iter(self._log_pending)))
            self.unmatched_log += 1

    @property
    def total_checked(self) -> int:
        return self.matched + self.mismatched

    @property
    def unmatched(self) -> int:
        return self.unmatched_feed + self.unmatched_log

    @property
    def mismatch_rate(self) -> float:
        total = self.total_checked
        return (self.mismatched / total) if total else 0.0

    @property
    def alert(self) -> bool:
        """True once matched+mismatched > 0 AND mismatch rate exceeds
        mismatch_alert_threshold (default 1%, per R18 dispatch)."""
        return self.total_checked > 0 and self.mismatch_rate > self.mismatch_alert_threshold

    def summary(self) -> Dict[str, Any]:
        return {
            "matched": self.matched,
            "mismatched": self.mismatched,
            "unmatched_feed": self.unmatched_feed,
            "unmatched_log": self.unmatched_log,
            "unmatched": self.unmatched,
            "total_checked": self.total_checked,
            "mismatch_rate": self.mismatch_rate,
            "alignment_rate": (self.matched / self.total_checked) if self.total_checked else 0.0,
            "alert": self.alert,
            "pending_feed": len(self._feed_pending),
            "pending_log": len(self._log_pending),
            "observed_offset_histogram": {str(k): v for k, v in sorted(self.observed_offset_histogram.items())},
            "in_memory_records_kept": len(self.records),
        }


@dataclass
class SeqFeedStats:
    """Zero-I/O counters, mirroring what tools/shadow/ws_feed.py's
    WsFeedRunner.message_counts reports for the Chainstack side, so a run's
    final summary can show both clocks' traffic side by side."""

    messages_received: int = 0
    blocks_delivered: int = 0
    gaps_detected: int = 0  # number of distinct missing-sequence episodes
    missing_sequence_count: int = 0  # total count of individual missing sequence numbers across all episodes
    reconnects: int = 0
    parse_errors: int = 0
    unexpected_version_count: int = 0
    long_disconnects_gt_5s: int = 0
    last_sequence_number: Optional[int] = None
    # R18-C6 (audit M4 item 4): frames carrying ONLY a confirmedSequenceNumber
    # (no "messages" field at all) are a normal, documented Nitro feed frame
    # type -- not a parse failure -- so they get their own counter instead of
    # inflating parse_errors (see _handle_frame's confirm-only branch below).
    confirm_only_frames: int = 0
    # Every parse_errors increment also bumps one bucket here, keyed by WHY
    # (e.g. "invalid_json", "messages_not_list", "message_not_dict",
    # "missing_sequence_number", "invalid_sequence_number") so a run's
    # summary can show what kind of malformed frame actually occurred
    # instead of one opaque total.
    parse_error_reasons: Dict[str, int] = field(default_factory=dict)
    # R18-C6 item 1: count of l2Msg payloads that failed to decode (when
    # on_tx_hashes is wired) -- see decode_l2_msg_tx_hashes.decode_error.
    l2msg_decode_errors: int = 0
    # R20-LOOPSTALL: interval between the STARTS of consecutive _handle_frame
    # calls (the reader coroutine's own per-frame cadence). A healthy feed
    # delivers a frame every few hundred ms at most; a large max / >1s count
    # means either this reader coroutine was starved by something else on
    # the shared event loop or the feed itself went quiet -- read it together
    # with the pipeline's event_loop_lag probe to tell those apart. The gap
    # across a reconnect is NOT counted (see SeqFeedClient.run_forever).
    frame_gap_max_s: float = 0.0
    frame_gap_gt_1s: int = 0

    # R20-FEEDOBS: decode statistics
    l2msg_decode_error_reasons: Dict[str, int] = field(default_factory=dict)
    l2_kind_counts: Dict[str, int] = field(default_factory=dict)
    signed_tx_total: int = 0
    header_kind_counts: Dict[str, int] = field(default_factory=dict)
    txs_per_block_histogram: Dict[int, int] = field(default_factory=dict)

    def _bump_parse_error(self, reason: str) -> None:
        self.parse_errors += 1
        self.parse_error_reasons[reason] = self.parse_error_reasons.get(reason, 0) + 1

    def _bump_decode_error_reason(self, reason_str: str) -> None:
        reason = _classify_l2msg_decode_error(reason_str)
        if reason not in self.l2msg_decode_error_reasons and len(self.l2msg_decode_error_reasons) >= 50:
            reason = "__other__"
        self.l2msg_decode_error_reasons[reason] = self.l2msg_decode_error_reasons.get(reason, 0) + 1

    def _bump_header_kind(self, kind: int) -> None:
        k = str(kind)
        self.header_kind_counts[k] = self.header_kind_counts.get(k, 0) + 1

    def _record_l2_kinds(self, counts: Dict[int, int]) -> None:
        for k, v in counts.items():
            ks = str(k)
            self.l2_kind_counts[ks] = self.l2_kind_counts.get(ks, 0) + v

    def _record_txs_per_block(self, count: int) -> None:
        self.txs_per_block_histogram[count] = self.txs_per_block_histogram.get(count, 0) + 1

    def decode_summary(self) -> Dict[str, Any]:
        """R20-FEEDOBS: structured summary of l2Msg decoding for run_summary.json (seq_feed_decode key)."""
        p50, p90, max_tx = 0, 0, 0
        total_blocks = sum(self.txs_per_block_histogram.values())
        if total_blocks > 0:
            sorted_counts = sorted(self.txs_per_block_histogram.items(), key=lambda kv: kv[0])
            max_tx = sorted_counts[-1][0]
            target_p50 = total_blocks * 0.5
            target_p90 = total_blocks * 0.9
            running = 0
            p50_found = False
            p90_found = False
            for num_tx, count in sorted_counts:
                running += count
                if not p50_found and running >= target_p50:
                    p50 = num_tx
                    p50_found = True
                if not p90_found and running >= target_p90:
                    p90 = num_tx
                    p90_found = True
                    break

        return {
            "messages_received": self.messages_received,
            "blocks_delivered": self.blocks_delivered,
            "l2msg_decode_errors": self.l2msg_decode_errors,
            "l2msg_decode_error_reasons": dict(self.l2msg_decode_error_reasons),
            "l2_kind_counts": dict(self.l2_kind_counts),
            "signed_tx_total": self.signed_tx_total,
            "txs_per_block": {
                "p50": p50,
                "p90": p90,
                "max": max_tx,
                "sample_count": total_blocks,
            },
            "header_kind_counts": dict(self.header_kind_counts),
        }

    def as_dict(self) -> Dict[str, Any]:
        return {
            "messages_received": self.messages_received,
            "blocks_delivered": self.blocks_delivered,
            "gaps_detected": self.gaps_detected,
            "missing_sequence_count": self.missing_sequence_count,
            "reconnects": self.reconnects,
            "parse_errors": self.parse_errors,
            "parse_error_reasons": dict(self.parse_error_reasons),
            "confirm_only_frames": self.confirm_only_frames,
            "l2msg_decode_errors": self.l2msg_decode_errors,
            "l2msg_decode_error_reasons": dict(self.l2msg_decode_error_reasons),
            "l2_kind_counts": dict(self.l2_kind_counts),
            "signed_tx_total": self.signed_tx_total,
            "unexpected_version_count": self.unexpected_version_count,
            "long_disconnects_gt_5s": self.long_disconnects_gt_5s,
            "last_sequence_number": self.last_sequence_number,
            "frame_gap_max_s": round(self.frame_gap_max_s, 6),
            "frame_gap_gt_1s": self.frame_gap_gt_1s,
        }


def _callback_takes_header_ts(fn: Any) -> bool:
    """fix2 (INFO): capability probe, decided ONCE per callback instead of an `except TypeError` fallback
    (which re-invoked the callback whenever the downstream code itself raised TypeError). True iff `fn`
    can take (block_number, received_ns, header_timestamp) positionally. Unknown signature -> False
    (legacy 2-argument call)."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    n_pos = 0
    for prm in sig.parameters.values():
        if prm.kind is inspect.Parameter.VAR_POSITIONAL:
            return True
        if prm.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD):
            n_pos += 1
    return n_pos >= 3


class SeqFeedClient:
    """
    Async client for the RH public sequencer feed. For every message in
    every frame, calls on_block(block_number, local_arrival_monotonic_ns) --
    the SAME call signature as ws_feed.WsFeedRunner's on_new_head callback,
    so tools/shadow/runner.py can wire either one into
    tools.shadow.pipeline.SignalPipeline.on_new_head interchangeably (see
    runner.py's --block-clock flag).

    Count-and-forward by default: unless constructed with on_tx_hashes set,
    never decodes the l2Msg payload (this process only needs "a block
    arrived", not its contents) -- never touches Chainstack, never signs or
    sends anything either way.

    R18-C6: when on_tx_hashes is provided, ALSO decodes each message's
    l2Msg into its contained tx hash(es) (see decode_l2_msg_tx_hashes) and
    calls on_tx_hashes(block_number, tx_hashes) -- callers feed that
    straight into OffsetChecker.record_feed() to calibrate
    SEQUENCE_TO_BLOCK_OFFSET per-transaction. A decode failure is counted in
    stats.l2msg_decode_errors and otherwise ignored (block delivery via
    on_block is unaffected either way).

    R20-FEEDOBS: frame_recorder records raw WS frames in background;
    enable_l2_decode decodes l2Msg and populates stats even if on_tx_hashes is None.
    """

    def __init__(
        self,
        on_block: Callable[..., None],
        feed_url: str = FEED_URL,
        expected_version: int = EXPECTED_MESSAGE_VERSION,
        long_disconnect_seconds: float = 5.0,
        on_tx_hashes: Optional[Callable[[int, List[str]], None]] = None,
        frame_recorder: Optional[FeedFrameRecorder] = None,
        enable_l2_decode: bool = False,
    ) -> None:
        self.on_block = on_block
        self._on_block_probed: Any = None
        self._on_block_takes_ts: bool = False
        self.feed_url = feed_url
        self.expected_version = expected_version
        self.long_disconnect_seconds = long_disconnect_seconds
        self.on_tx_hashes = on_tx_hashes
        self.frame_recorder = frame_recorder
        self.enable_l2_decode = enable_l2_decode
        self.stats = SeqFeedStats()
        self._last_message_monotonic: Optional[float] = None
        self._outage_logged = False
        self._last_frame_monotonic: Optional[float] = None  # R20-LOOPSTALL

    def decode_summary(self) -> Dict[str, Any]:
        """R20-FEEDOBS: summary provider for pipeline / run_summary (seq_feed_decode key)."""
        return self.stats.decode_summary()

    def _handle_frame(self, raw: str) -> None:
        """Pure parse-and-dispatch for one WS text frame. No I/O, no sleeps --
        directly unit-testable against recorded frame strings."""
        if self.frame_recorder is not None:
            self.frame_recorder.record_frame(raw)

        # R20-LOOPSTALL: adjacent-frame processing interval (see SeqFeedStats.frame_gap_max_s).
        now_frame = time.monotonic()
        if self._last_frame_monotonic is not None:
            gap = now_frame - self._last_frame_monotonic
            if gap > self.stats.frame_gap_max_s:
                self.stats.frame_gap_max_s = gap
            if gap > 1.0:
                self.stats.frame_gap_gt_1s += 1
        self._last_frame_monotonic = now_frame
        try:
            env = json.loads(raw)
        except Exception:
            self.stats._bump_parse_error("invalid_json")
            return

        version = env.get("version")
        if version is not None and version != self.expected_version:
            self.stats.unexpected_version_count += 1

        messages = env.get("messages")
        if messages is None:
            # R18-C6 item 4: a real Nitro feed frame carrying ONLY
            # confirmedSequenceNumber (no "messages" field) is a normal
            # "here's the latest L1-confirmed sequence number" heartbeat,
            # not a malformed frame -- do not count it as a parse error.
            if "confirmedSequenceNumber" in env:
                self.stats.confirm_only_frames += 1
                return
            self.stats._bump_parse_error("messages_missing_and_no_confirmed_sequence_number")
            return
        if not isinstance(messages, list):
            self.stats._bump_parse_error("messages_not_list")
            return

        for m in messages:
            if not isinstance(m, dict):
                self.stats._bump_parse_error("message_not_dict")
                continue
            seq_raw = m.get("sequenceNumber")
            if seq_raw is None:
                self.stats._bump_parse_error("missing_sequence_number")
                continue
            try:
                seq = int(seq_raw)
            except (TypeError, ValueError):
                self.stats._bump_parse_error("invalid_sequence_number")
                continue

            self.stats.messages_received += 1
            self._outage_logged = False
            self._last_message_monotonic = time.monotonic()

            if self.stats.last_sequence_number is not None:
                expected = self.stats.last_sequence_number + 1
                if seq > expected:
                    self.stats.gaps_detected += 1
                    self.stats.missing_sequence_count += seq - expected
                # seq <= last_sequence_number: duplicate/out-of-order
                # retransmit -- not a gap, last_sequence_number below only
                # ever advances forward.
            if self.stats.last_sequence_number is None or seq > self.stats.last_sequence_number:
                self.stats.last_sequence_number = seq

            msg_inner = (m.get("message") or {}).get("message", {})
            header = msg_inner.get("header") or {}
            header_ts_raw = header.get("timestamp")
            header_ts = None
            if header_ts_raw is not None:
                try:
                    header_ts = int(header_ts_raw)
                except (ValueError, TypeError):
                    header_ts = None

            block_number = seq + SEQUENCE_TO_BLOCK_OFFSET
            received_ns = time.monotonic_ns()
            if self.on_block is not self._on_block_probed:  # (re)probe only if the callback object changed
                self._on_block_takes_ts = _callback_takes_header_ts(self.on_block)
                self._on_block_probed = self.on_block
            if self._on_block_takes_ts:
                self.on_block(block_number, received_ns, header_ts)
            else:
                self.on_block(block_number, received_ns)
            self.stats.blocks_delivered += 1

            if self.on_tx_hashes is not None or self.enable_l2_decode:
                header_kind = header.get("kind")
                if header_kind is not None:
                    self.stats._bump_header_kind(header_kind)

                # R20-FEEDOBS: Nitro BroadcastFeedMessage header.kind == 3 is L1MessageType_L2Message.
                # If header.kind is present and != 3 (e.g. kind=12 batch report), skip l2Msg decoding.
                if header_kind is not None and header_kind != 3:
                    continue

                l2msg_b64 = msg_inner.get("l2Msg")
                if isinstance(l2msg_b64, str):
                    decoded = decode_l2_msg_tx_hashes(l2msg_b64)
                    self.stats._record_l2_kinds(decoded.kind_counts)
                    if decoded.decode_error is not None:
                        self.stats.l2msg_decode_errors += 1
                        self.stats._bump_decode_error_reason(decoded.decode_error)
                    else:
                        tx_count = len(decoded.tx_hashes)
                        self.stats.signed_tx_total += decoded.kind_counts.get(L2_MSG_KIND_SIGNED_TX, tx_count)
                        self.stats._record_txs_per_block(tx_count)
                        if self.on_tx_hashes is not None and decoded.tx_hashes:
                            self.on_tx_hashes(block_number, decoded.tx_hashes)

    async def run_forever(self, max_runtime_seconds: Optional[float] = None) -> None:
        """
        Lazily imports `websockets` -- kept out of module scope so importing
        tools.shadow.seq_feed for its pure _handle_frame/stats pieces never
        requires the dependency to be installed (same contract as
        ws_feed.WsFeedRunner.run_forever).
        """
        import websockets  # noqa: local import by design, see docstring above

        start = time.monotonic()
        connect_attempt = 0
        # R18-C6 item 3: tracked separately from connect_attempt (which is
        # reset to 0 on every successful connect, below, so backoff restarts
        # from 1s) so the reconnects counter still means what it always
        # meant: "connected again after having connected at least once
        # before" -- not "connect_attempt happens to be > 1 right now".
        ever_connected = False

        def _deadline_hit() -> bool:
            return max_runtime_seconds is not None and (time.monotonic() - start) >= max_runtime_seconds

        while not _deadline_hit():
            connect_attempt += 1
            try:
                async with websockets.connect(
                    self.feed_url,
                    additional_headers={
                        "Arbitrum-Feed-Client-Version": FEED_CLIENT_VERSION,
                        "User-Agent": "rh-shadow-seq-feed/1.0",
                    },
                    ping_interval=20,
                    ping_timeout=20,
                    open_timeout=15,
                    max_size=None,  # feed frames can be large; never truncate/reject on size
                ) as ws:
                    if ever_connected:
                        self.stats.reconnects += 1
                    ever_connected = True
                    # R18-C6 item 3: a successful connect means the backoff
                    # ladder should start over -- without this reset,
                    # connect_attempt only ever grows across the whole
                    # run_forever() call, so a failure after many HOURS of
                    # stable connection would start its backoff already near
                    # the 30s cap instead of back at 1s.
                    connect_attempt = 0
                    self._last_frame_monotonic = None  # R20-LOOPSTALL: a reconnect gap is not a frame gap
                    while not _deadline_hit():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=30.0)
                        except asyncio.TimeoutError:
                            continue
                        self._handle_frame(raw)
                        # R20-LOOPSTALL: wait_for(ws.recv()) does not yield when a frame is
                        # already buffered -- give the other coroutines on this loop a turn.
                        await yield_to_loop()
            except Exception as ex:
                outage_since = self._last_message_monotonic if self._last_message_monotonic is not None else start
                outage_seconds = time.monotonic() - outage_since
                if outage_seconds > self.long_disconnect_seconds and not self._outage_logged:
                    self.stats.long_disconnects_gt_5s += 1
                    self._outage_logged = True
                    print(
                        f"[seq_feed] WARNING: disconnected for {outage_seconds:.1f}s so far "
                        f"(attempt {connect_attempt}, {ex!r})",
                        file=sys.stderr,
                    )
                backoff = min(30.0, 1.0 * (2 ** max(0, connect_attempt - 1)))
                await asyncio.sleep(backoff)
