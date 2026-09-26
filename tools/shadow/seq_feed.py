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
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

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

    def as_dict(self) -> Dict[str, Any]:
        return {
            "messages_received": self.messages_received,
            "blocks_delivered": self.blocks_delivered,
            "gaps_detected": self.gaps_detected,
            "missing_sequence_count": self.missing_sequence_count,
            "reconnects": self.reconnects,
            "parse_errors": self.parse_errors,
            "unexpected_version_count": self.unexpected_version_count,
            "long_disconnects_gt_5s": self.long_disconnects_gt_5s,
            "last_sequence_number": self.last_sequence_number,
        }


class SeqFeedClient:
    """
    Async client for the RH public sequencer feed. For every message in
    every frame, calls on_block(block_number, local_arrival_monotonic_ns) --
    the SAME call signature as ws_feed.WsFeedRunner's on_new_head callback,
    so tools/shadow/runner.py can wire either one into
    tools.shadow.pipeline.SignalPipeline.on_new_head interchangeably (see
    runner.py's --block-clock flag).

    Pure count-and-forward: never decodes the l2Msg payload (this process
    only needs "a block arrived", not its contents), never touches
    Chainstack, never signs or sends anything.
    """

    def __init__(
        self,
        on_block: Callable[[int, int], None],
        feed_url: str = FEED_URL,
        expected_version: int = EXPECTED_MESSAGE_VERSION,
        long_disconnect_seconds: float = 5.0,
    ) -> None:
        self.on_block = on_block
        self.feed_url = feed_url
        self.expected_version = expected_version
        self.long_disconnect_seconds = long_disconnect_seconds
        self.stats = SeqFeedStats()
        self._last_message_monotonic: Optional[float] = None
        self._outage_logged = False

    def _handle_frame(self, raw: str) -> None:
        """Pure parse-and-dispatch for one WS text frame. No I/O, no sleeps --
        directly unit-testable against recorded frame strings."""
        try:
            env = json.loads(raw)
        except Exception:
            self.stats.parse_errors += 1
            return

        version = env.get("version")
        if version is not None and version != self.expected_version:
            self.stats.unexpected_version_count += 1

        messages = env.get("messages")
        if not isinstance(messages, list):
            self.stats.parse_errors += 1
            return

        for m in messages:
            if not isinstance(m, dict):
                self.stats.parse_errors += 1
                continue
            seq_raw = m.get("sequenceNumber")
            if seq_raw is None:
                self.stats.parse_errors += 1
                continue
            try:
                seq = int(seq_raw)
            except (TypeError, ValueError):
                self.stats.parse_errors += 1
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

            block_number = seq + SEQUENCE_TO_BLOCK_OFFSET
            received_ns = time.monotonic_ns()
            self.on_block(block_number, received_ns)
            self.stats.blocks_delivered += 1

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
                    if connect_attempt > 1:
                        self.stats.reconnects += 1
                    while not _deadline_hit():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=30.0)
                        except asyncio.TimeoutError:
                            continue
                        self._handle_frame(raw)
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
