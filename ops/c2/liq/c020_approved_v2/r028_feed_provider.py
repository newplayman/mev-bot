"""Same-process Nitro feed -> signed transaction -> trusted calldata trigger path."""
from __future__ import annotations

import hashlib
import queue
import socket
import threading
import time
from collections import deque
from pathlib import Path

from scripts.liq_wsnet import feed_conn_guard
from tools import feed_recorder
from tools import r029_offline_decoder as decoder

DEFAULT_FEED_LOCK = feed_recorder.DEFAULT_LOCK_FILE


def _rlp(data: bytes):
    """Decode one canonical RLP item and reject trailing or truncated bytes."""
    def item(pos):
        if pos >= len(data):
            raise ValueError("truncated RLP")
        b = data[pos]
        if b < 0x80:
            return bytes([b]), pos + 1
        if b <= 0xB7:
            n = b - 0x80
            end = pos + 1 + n
            if end > len(data) or (n == 1 and data[pos + 1] < 0x80):
                raise ValueError("noncanonical RLP string")
            return data[pos + 1:end], end
        if b <= 0xBF:
            ll = b - 0xB7
            if pos + 1 + ll > len(data): raise ValueError("truncated RLP length")
            n = int.from_bytes(data[pos + 1:pos + 1 + ll], "big")
            if n < 56: raise ValueError("noncanonical RLP length")
            start, end = pos + 1 + ll, pos + 1 + ll + n
            if end > len(data): raise ValueError("truncated RLP string")
            return data[start:end], end
        if b <= 0xF7:
            n = b - 0xC0
            start, end = pos + 1, pos + 1 + n
        else:
            ll = b - 0xF7
            if pos + 1 + ll > len(data): raise ValueError("truncated RLP length")
            n = int.from_bytes(data[pos + 1:pos + 1 + ll], "big")
            if n < 56: raise ValueError("noncanonical RLP length")
            start, end = pos + 1 + ll, pos + 1 + ll + n
        if end > len(data): raise ValueError("truncated RLP list")
        values, cur = [], start
        while cur < end:
            value, cur = item(cur)
            values.append(value)
        if cur != end: raise ValueError("invalid RLP list boundary")
        return values, end
    result, end = item(0)
    if end != len(data): raise ValueError("trailing RLP data")
    return result


def signed_tx_fields(raw: bytes) -> tuple[str, str, str]:
    """Return (to, calldata, type) for signed legacy/type-1/type-2 tx bytes."""
    if raw and raw[0] in (1, 2):
        tx_type = raw[0]
        fields = _rlp(raw[1:])
        expected = 11 if tx_type == 1 else 12
        to_index, data_index = ((4, 6) if tx_type == 1 else (5, 7))
    else:
        tx_type, fields, expected, to_index, data_index = 0, _rlp(raw), 9, 3, 5
    if not isinstance(fields, list) or len(fields) != expected:
        raise ValueError("signed transaction field count mismatch")
    to_bytes, calldata = fields[to_index], fields[data_index]
    if not isinstance(to_bytes, bytes) or len(to_bytes) != 20 or not isinstance(calldata, bytes):
        raise ValueError("contract destination/calldata missing")
    return "0x" + to_bytes.hex(), "0x" + calldata.hex(), str(tx_type)


class NitroFeedProvider:
    """TriggerSource that receives, decodes and matches inside the runner process."""
    def __init__(self, target_pool: str | list[str] | set[str], trusted_router_selectors: dict,
                 client=None, frame_decoder=decoder.decode_single_frame, lock_path=None,
                 r046_seed: int | None = None):
        self.candidate_pools = ({str(x).lower() for x in target_pool}
                                if isinstance(target_pool, (list, tuple, set)) else {target_pool.lower()})
        self.target_pool = next(iter(sorted(self.candidate_pools)), "")
        self.registry = {str(k).lower(): {str(s).lower() for s in v}
                         for k, v in trusted_router_selectors.items()}
        self._injected_client = client is not None
        self.client = client or feed_recorder.FeedWebSocketClient()
        self.frame_decoder = frame_decoder
        self.frame_index = 0
        self.reconnect_count = 0
        self.connected_at = None
        self.last_event = None
        self.lock_fd = None
        self.seen_tx_hashes = set()
        self.lock_path = Path(lock_path or DEFAULT_FEED_LOCK)
        self.pending_events = deque()
        self.events = queue.Queue(maxsize=256)
        self.reader = None
        self.reader_stop = threading.Event()
        self.reader_error = None
        self.dropped_events = 0
        self.latest_seen_seq = None
        import random
        self.r046_rng = random.Random(r046_seed) if r046_seed is not None else None
        self.r046_seed = r046_seed

    def connect(self, timeout=15.0):
        if self.lock_fd is None:
            self.lock_fd = feed_recorder.acquire_feed_lock(self.lock_path)
        try:
            clean, _reason = feed_recorder.check_existing_feed_connections()
            if not clean:
                raise ConnectionError("existing feed connection/process detected; no new connection")
            for attempt in range(4):
                try:
                    headers = self.client.connect(timeout=timeout)
                    if "101" not in str(headers.get(":status", "101")):
                        raise ConnectionError("feed websocket upgrade failed")
                    self.connected_at = time.monotonic()
                    self.reader_stop.clear()
                    self.reader = threading.Thread(target=self._reader_loop, name="r028-feed-reader", daemon=False)
                    self.reader.start()
                    return headers
                except (feed_recorder.FeedHttp4xxError, feed_conn_guard.FeedGuardRefused):
                    raise  # 4xx / guard refusal: ban already persisted by the client; never retry
                except Exception:
                    try:
                        self.client.close()
                    except Exception:
                        pass
                    if self._injected_client or attempt == 3:
                        raise
                    time.sleep(60)
                    self.client = feed_recorder.FeedWebSocketClient()
            raise ConnectionError("feed reconnect attempts exhausted")
        except Exception:
            self.close()
            raise

    def _read_next_event(self, deadline: float):
        if self.pending_events:
            return self.pending_events.popleft()
        while time.monotonic() < deadline:
            if self.client.sock is not None:
                self.client.sock.settimeout(max(0.001, deadline - time.monotonic()))
            try:
                frame = self.client.read_frame()
            except socket.timeout:
                return None
            except (feed_recorder.FeedHttp4xxError, feed_conn_guard.FeedGuardRefused):
                raise
            except Exception:
                if not self._reconnect():
                    raise
                continue
            recv_ns = getattr(self.client, "last_recv_monotonic_ns", 0) or time.monotonic_ns()
            if frame is None:
                if self._reconnect():
                    continue
                return None
            opcode, payload = frame
            if opcode in (8, 9, 10):
                continue
            self.frame_index += 1
            decoded = self.frame_decoder(payload, self.frame_index)
            if decoded.decode_status != "SUCCESS":
                self.latest_seen_seq = None
                continue
            decode_ns = time.monotonic_ns()
            frame_events = []
            for message in decoded.messages:
                seq = getattr(message, "sequence_number", None)
                if type(seq) is int:
                    self.latest_seen_seq = seq if self.latest_seen_seq is None else max(self.latest_seen_seq, seq)
                else:
                    self.latest_seen_seq = None
                for tx_ordinal, tx in enumerate(message.txs):
                    try:
                        to, calldata, tx_type = signed_tx_fields(tx.raw_bytes)
                    except (TypeError, ValueError):
                        continue
                    selector = calldata[:10].lower() if len(calldata) >= 10 else "0x"
                    allowed = self.registry.get(to, set())
                    if selector not in allowed:
                        continue
                    if tx.tx_hash.lower() in self.seen_tx_hashes:
                        continue
                    self.seen_tx_hashes.add(tx.tx_hash.lower())
                    calldata_bytes = bytes.fromhex(calldata[2:])
                    match_ns = time.monotonic_ns()
                    event = {"seq": message.sequence_number, "recv_monotonic_ns": recv_ns,
                            "frame_ordinal": self.frame_index, "tx_ordinal": tx_ordinal,
                            "tx_hash": tx.tx_hash, "pool_address": "",
                            "candidate_pools": sorted(self.candidate_pools),
                            "swap_topic": "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
                            "match_method": "router_selector_proxy", "router_address": to,
                            "selector": selector, "calldata": calldata,
                            "evidence_sha256": hashlib.sha256(calldata_bytes).hexdigest(),
                            "tx_type": tx_type, "decode_monotonic_ns": decode_ns,
                            "match_monotonic_ns": match_ns,
                            "recv_to_decode_ns": decode_ns - recv_ns,
                            "decode_to_match_ns": match_ns - decode_ns}
                    frame_events.append(event)
            if frame_events:
                if self.r046_rng is not None:
                    if self.r046_rng.random() >= 0.5:
                        continue
                    frame_events = [self.r046_rng.choice(frame_events)]
                    frame_events[0]["r046_frame_sampled"] = True
                    frame_events[0]["r046_selection_seed"] = self.r046_seed
                    frame_events[0]["r046_sampling_probability"] = 0.5
                if len(frame_events) > self.events.maxsize:
                    self.dropped_events += len(frame_events) - self.events.maxsize
                    raise RuntimeError(
                        f"same-frame event cache overflow; dropped_events={self.dropped_events}; fail closed")
                self.pending_events.extend(frame_events[1:])
                self.last_event = frame_events[0]
                return frame_events[0]
        return None

    def _reader_loop(self):
        try:
            while not self.reader_stop.is_set():
                event = self._read_next_event(time.monotonic() + 1.0)
                if event is None:
                    if getattr(self.client, "sock", None) is None:
                        return
                    continue
                try:
                    self.events.put_nowait(event)
                except queue.Full:
                    # A slow consumer must never tear down the feed connection: drop the newest
                    # event (counted) and keep reading.
                    self.dropped_events += 1
        except Exception as exc:
            self.reader_error = exc
            self.reader_stop.set()

    def next_event(self, deadline: float):
        if self.reader is None:
            self.reader_stop.clear()
            self.reader = threading.Thread(target=self._reader_loop, name="r028-feed-reader", daemon=False)
            self.reader.start()
        while time.monotonic() < deadline:
            if self.reader_error is not None:
                raise RuntimeError("feed reader stopped") from self.reader_error
            try:
                event = self.events.get(timeout=max(0.001, min(0.1, deadline - time.monotonic())))
                event = dict(event)
                event.setdefault("frame_ordinal", event.get("seq"))
                event["queue_dequeue_mono_ns"] = time.monotonic_ns()
                event["queue_delay_ns"] = event["queue_dequeue_mono_ns"] - event["match_monotonic_ns"]
                return event
            except queue.Empty:
                continue
        return None

    def _reconnect(self) -> bool:
        if self._injected_client or self.reconnect_count >= 3:
            return False
        try:
            self.client.close()
            clean, _reason = feed_recorder.check_existing_feed_connections()
            if not clean:
                raise ConnectionError("existing feed connection/process detected; reconnect stopped")
            self.reconnect_count += 1
            time.sleep(60)
            self.client = feed_recorder.FeedWebSocketClient()
            self.client.connect()
            return True
        except Exception:
            self.close()
            raise

    def close(self):
        self.reader_stop.set()
        # Shutdown first: close() alone may leave a thread blocked in recv() on
        # platforms where another thread's close does not interrupt the syscall.
        sock = getattr(self.client, "sock", None)
        try:
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            try:
                self.client.close()
            except OSError:
                pass
        finally:
            if self.reader is not None:
                self.reader.join(timeout=2.0)
                if self.reader.is_alive():
                    # Keep the cross-process lock while a reader could still own a socket.
                    raise RuntimeError("feed reader did not stop; feed lock retained")
                self.reader = None
            if self.lock_fd is not None:
                feed_recorder.release_feed_lock(self.lock_fd, self.lock_path)
                self.lock_fd = None


def build_feed_runner(config, target_pool, adapter, journal, *, client=None, lock_path=None, **runner_options):
    """Production construction path shared by main and fake end-to-end coverage."""
    from scripts.liq_wsnet.r028_trigger_runner import R028TriggerRunner
    if config.get("feed_provider") == "rust_sidecar":
        from scripts.liq_wsnet.r040_sidecar_provider import RustSidecarTriggerSource
        socket_path = config.get("rust_sidecar_socket")
        if not isinstance(socket_path, str) or not socket_path:
            raise ValueError("rust_sidecar_socket is required when feed_provider=rust_sidecar")
        if config.get('rust_sidecar_binary'):
            for field in ('rust_sidecar_registry','rust_sidecar_runtime_config','rust_sidecar_lock_path'):
                if not isinstance(config.get(field),str) or not config[field]:
                    raise ValueError(f'{field} is required when launching the Rust sidecar')
        provider = RustSidecarTriggerSource(socket_path, target_pool,
            binary_path=config.get('rust_sidecar_binary'), feed_url_env=config.get('rust_feed_url_env','RUST_FEED_URL'),
            offline_mock=bool(config.get('rust_sidecar_offline_mock', False)),
            lock_path=config.get('rust_sidecar_lock_path'),
            config_path={'registry':config.get('rust_sidecar_registry'), 'runtime':config.get('rust_sidecar_runtime_config')}
                if config.get('rust_sidecar_binary') else None,
            log_path=config.get('rust_sidecar_log'),
            r046_seed=runner_options.get("seed") if runner_options.get("r046_triggered_mode") else None)
    else:
        provider = NitroFeedProvider(target_pool, config.get("trusted_router_selectors", {}),
                                     client=client, lock_path=lock_path,
                                     r046_seed=runner_options.get("seed") if runner_options.get("r046_triggered_mode") else None)
    return R028TriggerRunner(config, target_pool, adapter, provider, journal, **runner_options), provider
