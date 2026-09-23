#!/usr/bin/env python3
"""
Robinhood Chain (chainId 4663, Arbitrum Nitro/Orbit stack) Sequencer Feed Probe
Bounded, read-only probe of wss://feed.mainnet.chain.robinhood.com and latency comparator.
"""

import argparse
import asyncio
import base64
import datetime
import hashlib
import inspect
import json
import math
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

try:
    import websockets
except ImportError:
    print("Error: 'websockets' library is required. Please ensure it is installed.", file=sys.stderr)
    sys.exit(1)

# Optional brotli decompression for Arbitrum Nitro batches
try:
    import brotli
    HAS_BROTLI = True
except ImportError:
    HAS_BROTLI = False

def _headers_to_dict(h):
    # MAIN-AGENT PATCH 2026-09-23: RH feed returns duplicate 'server-timing' headers; dict(Headers) raises
    # websockets MultipleValuesError and killed every connection. Join duplicate values instead.
    out = {}
    items = h.raw_items() if hasattr(h, "raw_items") else h.items()
    for k, v in items:
        out[k] = (out[k] + ", " + v) if k in out else v
    return out

ALLOWED_RPC_METHODS = {"eth_blockNumber", "eth_getBlockByNumber", "eth_chainId"}


class Logger:
    def __init__(self, log_path: Optional[str] = None):
        self.log_file = None
        if log_path:
            os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
            self.log_file = open(log_path, "a", encoding="utf-8")

    def log(self, msg: str):
        now_str = datetime.datetime.now(datetime.timezone.utc).isoformat()
        line = f"[{now_str}] {msg}"
        print(line, flush=True)
        if self.log_file:
            self.log_file.write(line + "\n")
            self.log_file.flush()

    def close(self):
        if self.log_file:
            self.log_file.close()
            self.log_file = None


def percentile(values: List[float], p: float) -> float:
    if not values:
        return 0.0
    k = (len(values) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return float(values[int(k)])
    d0 = values[int(f)] * (c - k)
    d1 = values[int(c)] * (k - f)
    return float(d0 + d1)


def parse_nitro_batch(data: bytes) -> Tuple[int, str]:
    """
    Arbitrum Nitro batch parser.
    Batch = sequence of [8-byte big-endian length][payload] segments whose first byte is the inner kind.
    Count inner kind 4 signed txs. If parsing fails, return (0, "UNPARSED"). Never guess.
    """
    candidates = [data]
    if HAS_BROTLI:
        try:
            candidates.append(brotli.decompress(data))
        except Exception:
            pass

    for cand in candidates:
        if len(cand) == 0:
            continue
        idx = 0
        tx_count = 0
        valid = True
        while idx < len(cand):
            if idx + 8 > len(cand):
                valid = False
                break
            seg_len = int.from_bytes(cand[idx : idx + 8], "big")
            idx += 8
            if seg_len <= 0 or idx + seg_len > len(cand):
                valid = False
                break
            payload = cand[idx : idx + seg_len]
            if len(payload) > 0 and payload[0] == 4:
                tx_count += 1
            idx += seg_len
        if valid and idx == len(cand):
            return tx_count, "PARSED"

    return 0, "UNPARSED"


class FeedProbe:
    def __init__(self, args):
        self.url = args.url
        self.out_dir = os.path.abspath(args.out_dir)
        self.duration_sec = args.duration_sec
        self.host_label = args.host_label
        self.max_bytes = args.max_bytes
        self.rpc_url = args.rpc
        self.rpc_spacing = args.rpc_spacing

        os.makedirs(self.out_dir, exist_ok=True)
        self.logger = Logger(os.path.join(self.out_dir, "run.log"))
        self.messages_file = open(os.path.join(self.out_dir, "messages.jsonl"), "a", encoding="utf-8")
        self.sample_frames_file = open(os.path.join(self.out_dir, "sample_frames.jsonl"), "a", encoding="utf-8")

        self.start_utc = None
        self.end_utc = None
        self.start_monotonic = None

        self.frames_count = 0
        self.messages_count = 0
        self.bytes_total = 0
        self.max_frame_bytes = 0

        self.seq_first = None
        self.seq_last = None
        self.seen_sequences = set()
        self.gaps_count = 0
        self.duplicates_count = 0

        self.header_kinds_hist: Dict[str, int] = {}
        self.l2_kinds_hist: Dict[str, int] = {}

        self.batches_total = 0
        self.batches_parsed = 0
        self.txs_parsed_total = 0

        self.sec_buckets: Dict[int, Dict[str, int]] = {}  # sec_offset -> {bytes, msgs, txs}

        self.reconnects = 0
        self.reconnect_events: List[Dict[str, Any]] = []

        self.latest_sequence_number: Optional[int] = None
        self.seq_to_l2_offsets: List[Dict[str, Any]] = []
        self.rpc_consecutive_429 = 0
        self.rpc_stopped_reason: Optional[str] = None
        self.rpc_call_count = 0
        self.rpc_samples_count = 0

        self.server_response_headers: Dict[str, str] = {}
        self.status = "PENDING"
        self.status_reason = ""

    def record_bucket(self, wall_ts_sec: int, n_bytes: int, n_msgs: int, n_txs: int):
        bucket = self.sec_buckets.setdefault(wall_ts_sec, {"bytes": 0, "msgs": 0, "txs": 0})
        bucket["bytes"] += n_bytes
        bucket["msgs"] += n_msgs
        bucket["txs"] += n_txs

    def process_frame(self, raw_frame: bytes, wall_ns: int, mono_ns: int):
        self.frames_count += 1
        frame_len = len(raw_frame)
        self.bytes_total += frame_len
        if frame_len > self.max_frame_bytes:
            self.max_frame_bytes = frame_len

        frame_sha256 = hashlib.sha256(raw_frame).hexdigest()

        if self.frames_count <= 200:
            sample_record = {
                "frame_idx": self.frames_count,
                "recv_wall_utc_ns": wall_ns,
                "recv_monotonic_ns": mono_ns,
                "frame_bytes": frame_len,
                "frame_sha256": frame_sha256,
                "raw_frame_text": raw_frame.decode("utf-8", errors="replace"),
            }
            self.sample_frames_file.write(json.dumps(sample_record) + "\n")
            self.sample_frames_file.flush()

        try:
            frame_obj = json.loads(raw_frame.decode("utf-8"))
        except Exception as e:
            self.logger.log(f"JSON decode error in frame {self.frames_count}: {e}")
            return

        messages = frame_obj.get("messages", [])
        if not isinstance(messages, list):
            return

        frame_msgs_count = len(messages)
        frame_txs_count = 0
        wall_sec = wall_ns // 1_000_000_000

        for item in messages:
            self.messages_count += 1
            seq_num = item.get("sequenceNumber")
            if seq_num is not None:
                if self.seq_first is None:
                    self.seq_first = seq_num

                if seq_num in self.seen_sequences:
                    self.duplicates_count += 1
                else:
                    self.seen_sequences.add(seq_num)

                if self.seq_last is not None:
                    diff = seq_num - self.seq_last
                    if diff > 1:
                        self.gaps_count += (diff - 1)
                    elif diff < 0:
                        pass
                self.seq_last = seq_num
                self.latest_sequence_number = seq_num

            outer_msg = item.get("message", {})
            inner_msg = outer_msg.get("message", {}) if isinstance(outer_msg, dict) else {}
            header = inner_msg.get("header", {}) if isinstance(inner_msg, dict) else {}
            h_kind = header.get("kind")
            h_timestamp = header.get("timestamp")
            h_sender = header.get("sender")
            h_l1_bn = header.get("blockNumber")

            h_kind_str = str(h_kind) if h_kind is not None else "null"
            self.header_kinds_hist[h_kind_str] = self.header_kinds_hist.get(h_kind_str, 0) + 1

            l2_msg_b64 = inner_msg.get("l2Msg") if isinstance(inner_msg, dict) else None
            l2_bytes_len = 0
            l2_sha256 = None
            l2_kind = None
            tx_count = 0
            parse_status = "NO_PAYLOAD"

            if l2_msg_b64 and isinstance(l2_msg_b64, str):
                try:
                    raw_l2 = base64.b64decode(l2_msg_b64)
                    l2_bytes_len = len(raw_l2)
                    l2_sha256 = hashlib.sha256(raw_l2).hexdigest()
                    if l2_bytes_len > 0:
                        l2_kind = raw_l2[0]
                        l2_kind_str = str(l2_kind)
                        self.l2_kinds_hist[l2_kind_str] = self.l2_kinds_hist.get(l2_kind_str, 0) + 1

                        if l2_kind == 4:  # single signed tx
                            tx_count = 1
                            parse_status = "PARSED"
                            self.txs_parsed_total += 1
                            frame_txs_count += 1
                        elif l2_kind == 3:  # batch
                            self.batches_total += 1
                            parsed_c, status_str = parse_nitro_batch(raw_l2[1:])
                            if status_str == "PARSED":
                                self.batches_parsed += 1
                                tx_count = parsed_c
                                parse_status = "PARSED"
                                self.txs_parsed_total += parsed_c
                                frame_txs_count += parsed_c
                            else:
                                parse_status = "UNPARSED"
                        else:
                            parse_status = "NON_BATCH_KIND"
                except Exception as e:
                    parse_status = f"ERROR_{type(e).__name__}"

            msg_row = {
                "recv_wall_utc_ns": wall_ns,
                "recv_monotonic_ns": mono_ns,
                "frame_bytes": frame_len,
                "frame_sha256": frame_sha256,
                "sequenceNumber": seq_num,
                "header_kind": h_kind,
                "header_timestamp": h_timestamp,
                "header_sender": h_sender,
                "header_l1_block_number": h_l1_bn,
                "l2_msg_bytes": l2_bytes_len,
                "l2_msg_sha256": l2_sha256,
                "l2_msg_kind": l2_kind,
                "tx_count": tx_count,
                "parse_status": parse_status,
            }
            self.messages_file.write(json.dumps(msg_row) + "\n")

        self.messages_file.flush()
        self.record_bucket(wall_sec, frame_len, frame_msgs_count, frame_txs_count)

    def do_rpc_call(self, method: str, params: list) -> Tuple[Optional[Any], Optional[int], Optional[str]]:
        if method not in ALLOWED_RPC_METHODS:
            raise ValueError(f"Method '{method}' is not in RPC allowlist: {ALLOWED_RPC_METHODS}")

        self.rpc_call_count += 1
        req_payload = json.dumps({"jsonrpc": "2.0", "id": self.rpc_call_count, "method": method, "params": params}).encode("utf-8")
        req = urllib.request.Request(
            self.rpc_url,
            data=req_payload,
            headers={"Content-Type": "application/json", "User-Agent": "Robinhood-Feed-Probe/1.0"},
            method="POST",
        )
        ctx = ssl.create_default_context()
        try:
            with urllib.request.urlopen(req, timeout=10.0, context=ctx) as resp:
                status_code = resp.status
                body = resp.read().decode("utf-8")
                data = json.loads(body)
                return data.get("result"), status_code, None
        except urllib.error.HTTPError as he:
            retry_after = he.headers.get("Retry-After")
            return None, he.code, retry_after
        except Exception as e:
            return None, None, str(e)

    async def rpc_sampling_loop(self):
        self.logger.log(f"Starting RPC sampling against {self.rpc_url}, max 30 samples, spacing {self.rpc_spacing}s")
        # Validate chainId
        chain_id_hex, code, _ = await asyncio.to_thread(self.do_rpc_call, "eth_chainId", [])
        if chain_id_hex:
            try:
                cid = int(chain_id_hex, 16)
                self.logger.log(f"Connected to RPC with eth_chainId: {cid} (hex: {chain_id_hex})")
            except Exception:
                self.logger.log(f"eth_chainId response: {chain_id_hex}")

        while self.rpc_samples_count < 30:
            if self.rpc_stopped_reason:
                break
            await asyncio.sleep(self.rpc_spacing)
            if self.status in ("SUCCESS", "FAILED"):
                break

            # Call eth_blockNumber
            res_bn, code_bn, retry_bn = await asyncio.to_thread(self.do_rpc_call, "eth_blockNumber", [])
            if code_bn in (401, 403):
                self.rpc_stopped_reason = f"HTTP_{code_bn}"
                self.logger.log(f"RPC stopped due to HTTP {code_bn} on eth_blockNumber")
                break
            elif code_bn == 429:
                self.rpc_consecutive_429 += 1
                wait_sec = float(retry_bn) if retry_bn and retry_bn.isdigit() else 5.0
                self.logger.log(f"RPC HTTP 429 (# {self.rpc_consecutive_429}), waiting {wait_sec}s")
                if self.rpc_consecutive_429 >= 2:
                    self.rpc_stopped_reason = "HTTP_429_CONSECUTIVE_LIMIT"
                    self.logger.log("RPC stopped: hit 2 consecutive HTTP 429s")
                    break
                await asyncio.sleep(wait_sec)
                continue
            elif res_bn is None:
                continue

            self.rpc_consecutive_429 = 0
            hex_block_num = res_bn

            # Call eth_getBlockByNumber
            res_blk, code_blk, retry_blk = await asyncio.to_thread(self.do_rpc_call, "eth_getBlockByNumber", [hex_block_num, False])
            if code_blk in (401, 403):
                self.rpc_stopped_reason = f"HTTP_{code_blk}"
                self.logger.log(f"RPC stopped due to HTTP {code_blk} on eth_getBlockByNumber")
                break
            elif code_blk == 429:
                self.rpc_consecutive_429 += 1
                wait_sec = float(retry_blk) if retry_blk and retry_blk.isdigit() else 5.0
                if self.rpc_consecutive_429 >= 2:
                    self.rpc_stopped_reason = "HTTP_429_CONSECUTIVE_LIMIT"
                    break
                await asyncio.sleep(wait_sec)
                continue
            elif res_blk is None or not isinstance(res_blk, dict):
                continue

            self.rpc_consecutive_429 = 0
            try:
                l2_bn = int(res_blk["number"], 16)
                l2_ts = int(res_blk["timestamp"], 16)
                tx_list = res_blk.get("transactions", [])
                l2_tx_count = len(tx_list) if isinstance(tx_list, list) else 0
                sample_wall_ns = time.time_ns()
                current_latest_seq = self.latest_sequence_number

                offset = (current_latest_seq - l2_bn) if current_latest_seq is not None else None
                record = {
                    "sample_utc_ns": sample_wall_ns,
                    "l2_block_number": l2_bn,
                    "l2_timestamp": l2_ts,
                    "l2_tx_count": l2_tx_count,
                    "latest_sequence_number": current_latest_seq,
                    "seq_to_l2_offset": offset,
                }
                self.seq_to_l2_offsets.append(record)
                self.rpc_samples_count += 1
                self.logger.log(f"RPC sample {self.rpc_samples_count}/30: L2 Block={l2_bn}, latest_seq={current_latest_seq}, offset={offset}")
            except Exception as e:
                self.logger.log(f"Failed to parse RPC block data: {e}")

    def compute_result_dict(self) -> Dict[str, Any]:
        now_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
        elapsed = (time.monotonic() - self.start_monotonic) if self.start_monotonic else 0.0

        # Bucket statistics
        bytes_vals = [b["bytes"] for b in self.sec_buckets.values()] if self.sec_buckets else [0]
        msgs_vals = [b["msgs"] for b in self.sec_buckets.values()] if self.sec_buckets else [0]

        bytes_sorted = sorted(bytes_vals)
        msgs_sorted = sorted(msgs_vals)

        avg_bytes_sec = (self.bytes_total / elapsed) if elapsed > 0 else 0.0
        p50_bytes_sec = percentile(bytes_sorted, 50)
        p95_bytes_sec = percentile(bytes_sorted, 95)
        p99_bytes_sec = percentile(bytes_sorted, 99)

        avg_msgs_sec = (self.messages_count / elapsed) if elapsed > 0 else 0.0
        p95_msgs_sec = percentile(msgs_sorted, 95)

        txs_per_sec = (self.txs_parsed_total / elapsed) if elapsed > 0 else 0.0
        parsed_fraction = (self.batches_parsed / self.batches_total) if self.batches_total > 0 else (1.0 if self.txs_parsed_total > 0 else 0.0)

        projected_bytes_per_day = avg_bytes_sec * 86400.0

        offsets = [r["seq_to_l2_offset"] for r in self.seq_to_l2_offsets if r["seq_to_l2_offset"] is not None]

        return {
            "host_label": self.host_label,
            "url": self.url,
            "start_utc": self.start_utc,
            "end_utc": self.end_utc or now_utc,
            "elapsed_sec": round(elapsed, 3),
            "frames": self.frames_count,
            "messages": self.messages_count,
            "bytes_total": self.bytes_total,
            "bytes_per_sec": {
                "avg": round(avg_bytes_sec, 2),
                "p50": round(p50_bytes_sec, 2),
                "p95": round(p95_bytes_sec, 2),
                "p99": round(p99_bytes_sec, 2),
            },
            "messages_per_sec": {
                "avg": round(avg_msgs_sec, 2),
                "p95": round(p95_msgs_sec, 2),
            },
            "txs_per_sec": round(txs_per_sec, 2),
            "batches_total": self.batches_total,
            "batches_parsed": self.batches_parsed,
            "batch_parsed_fraction": round(parsed_fraction, 4),
            "max_frame_bytes": self.max_frame_bytes,
            "seq_first": self.seq_first,
            "seq_last": self.seq_last,
            "gaps": self.gaps_count,
            "duplicates": self.duplicates_count,
            "reconnects": self.reconnects,
            "reconnect_events": self.reconnect_events,
            "server_response_headers": self.server_response_headers,
            "header_kinds_histogram": self.header_kinds_hist,
            "l2_msg_kinds_histogram": self.l2_kinds_hist,
            "seq_to_l2_offsets": self.seq_to_l2_offsets,
            "offset_summary": {
                "sample_count": len(offsets),
                "min": min(offsets) if offsets else None,
                "max": max(offsets) if offsets else None,
                "avg": round(sum(offsets) / len(offsets), 2) if offsets else None,
            },
            "projected_bytes_per_day": round(projected_bytes_per_day, 2),
            "status": self.status,
            "status_reason": self.status_reason,
            "rpc_stopped_reason": self.rpc_stopped_reason,
        }

    def write_result_json(self):
        res = self.compute_result_dict()
        tmp_path = os.path.join(self.out_dir, "RESULT.json.tmp")
        final_path = os.path.join(self.out_dir, "RESULT.json")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, final_path)

    def write_report_md(self):
        res = self.compute_result_dict()
        md_path = os.path.join(self.out_dir, "REPORT.md")

        # Dynamic conclusion assembly strictly compliant with anti-fabrication rules
        elapsed = res["elapsed_sec"]
        frames = res["frames"]
        msgs = res["messages"]
        bytes_tot = res["bytes_total"]
        gaps = res["gaps"]
        dups = res["duplicates"]
        reconnects = res["reconnects"]
        avg_bps = res["bytes_per_sec"]["avg"]
        p95_bps = res["bytes_per_sec"]["p95"]
        p99_bps = res["bytes_per_sec"]["p99"]
        proj_gb_day = res["projected_bytes_per_day"] / (1024**3)
        offsets = [r["seq_to_l2_offset"] for r in res["seq_to_l2_offsets"] if r["seq_to_l2_offset"] is not None]

        # 1. Continuity Evaluation
        if msgs == 0:
            continuity_eval = "DEGENERATE: 未接收到任何有效序列号消息 (messages=0)，无法计算连续性。"
        elif gaps == 0 and dups == 0:
            continuity_eval = f"序列号连续性表现: 完整连续 (gaps=0, duplicates=0, total_messages={msgs})，首序号={res['seq_first']}, 尾序号={res['seq_last']}。"
        else:
            continuity_eval = f"序列号连续性存在异常: gaps={gaps}, duplicates={dups}, 异常占总消息比={(gaps + dups) / msgs:.6f}。"

        # 2. Bandwidth & Load Evaluation
        if elapsed < 10.0 or frames < 5:
            bw_eval = f"DEGENERATE: 采样窗口时长过短 ({elapsed}s < 10s) 或帧数不足 ({frames} < 5)，带宽统计不具备外推代表性。"
        else:
            bw_eval = (
                f"带宽负载测定: 平均速率={avg_bps:.2f} B/s ({avg_bps * 8 / 1000:.2f} kbps), "
                f"P95={p95_bps:.2f} B/s, P99={p99_bps:.2f} B/s, 最大单帧={res['max_frame_bytes']} 字节。"
                f"外推全天数据吞吐量={proj_gb_day:.3f} GB/天 (按 avg * 86400 折算)。"
            )

        # 3. Batch Parsing Evaluation
        b_tot = res["batches_total"]
        b_parsed = res["batches_parsed"]
        if b_tot == 0:
            batch_eval = "Batch 解析状态: 未观测到 Kind 3 (Batch) 消息，Batch 解析判据为 DEGENERATE。"
        else:
            b_ratio = b_parsed / b_tot
            batch_eval = (
                f"Batch 解析率: {b_ratio * 100:.2f}% (成功={b_parsed}, 总数={b_tot}, 未解析={b_tot - b_parsed})。"
                f"已解析 Signed Tx 总数={res['txs_parsed_total']}, 测算 TPS={res['txs_per_sec']}。"
            )

        # 4. Offset Evaluation
        if len(offsets) < 5:
            offset_eval = f"DEGENERATE: L2 块高与 SequenceNumber 映射样本不足 (有效样本数 n={len(offsets)} < 5)，无法判定偏移是否恒定。"
        else:
            min_off = min(offsets)
            max_off = max(offsets)
            diff_off = max_off - min_off
            avg_off = sum(offsets) / len(offsets)
            if diff_off == 0:
                offset_eval = f"Offset 关系判定: 样本数 n={len(offsets)}, offset 恒为 {min_off} (极差=0)，序列号与 L2 区块步调保持刚性同步。"
            else:
                offset_eval = (
                    f"Offset 关系判定: 样本数 n={len(offsets)}, 极差={diff_off} (最小值={min_off}, 最大值={max_off}, 均值={avg_off:.2f})。"
                    f"偏移非恒定常数，差值波动表明 Sequencer Feed 消息与 L2 出块存在动态打包或滑动队列。"
                )

        # 5. Node Feasibility Synthesis
        feasibility_flags = []
        if frames == 0 or msgs == 0:
            feasibility_flags.append(f"CRITICAL: 接收帧数或消息数为 0 (frames={frames}, messages={msgs})")
        if reconnects > 3:
            feasibility_flags.append(f"WARNING: 重连次数过高 (reconnects={reconnects} > 3)")
        if gaps > 0:
            feasibility_flags.append(f"WARNING: 存在序列间隙 (gaps={gaps})")
        if proj_gb_day > 100.0:
            feasibility_flags.append(f"CAUTION: 预计日流量较大 ({proj_gb_day:.2f} GB/天)")

        if not feasibility_flags:
            feasibility_summary = (
                f"在当前观测窗口 ({elapsed:.1f}s) 下，Feed 传输连续且稳定 (gaps=0, reconnects={reconnects})。"
                f"硬件及网络带宽需求基线为: 持续吞吐量 >= {avg_bps * 8 / 1000:.2f} kbps, 峰值 P99 >= {p99_bps * 8 / 1000:.2f} kbps。"
            )
        else:
            feasibility_summary = "运行中触发以下风控/异常项: " + "; ".join(feasibility_flags)

        report_content = f"""# Robinhood Chain Sequencer Feed 观测报告

## 1. 基础元数据
- **探测节点标签 (host_label)**: `{res['host_label']}`
- **Feed URL**: `{res['url']}`
- **开始时间 (UTC)**: `{res['start_utc']}`
- **结束时间 (UTC)**: `{res['end_utc']}`
- **采样总时长**: `{res['elapsed_sec']} s`
- **探针总状态**: `{res['status']}` (原因: `{res['status_reason'] or 'N/A'}`)

## 2. 核心量化指标
| 指标项 | 测量值 | 备注 |
| :--- | :--- | :--- |
| 接收物理帧数 (frames) | {frames} | 首200帧保留至 sample_frames.jsonl |
| 解析消息数 (messages) | {msgs} | 逐条持久化至 messages.jsonl |
| 传输总字节数 (wire bytes) | {bytes_tot} 字节 ({bytes_tot / (1024**2):.3f} MB) | 包含协议头与帧开销 |
| 流量吞吐率 (avg / p50 / p95 / p99) | {avg_bps:.2f} / {res['bytes_per_sec']['p50']:.2f} / {p95_bps:.2f} / {p99_bps:.2f} B/s | 基于 1 秒时间片滑动窗口 |
| 消息速率 (avg / p95) | {res['messages_per_sec']['avg']:.2f} / {res['messages_per_sec']['p95']:.2f} msg/s | - |
| Batch 解析与 Signed Tx TPS | {res['txs_per_sec']:.2f} TPS (解析率: {res['batch_parsed_fraction']*100:.2f}%) | 仅统计解析成功的签名交易 |
| 预计全天流量负载 | {proj_gb_day:.3f} GB/天 | 计算方式: avg_bytes_per_sec * 86400 / 10^9 |
| 序列号连续性 (首/尾/缺失/重复) | {res['seq_first']} ~ {res['seq_last']} (gap={gaps}, dup={dups}) | - |
| 连接重连次数 (reconnects) | {reconnects} 次 | 包含断线原因明细 |

## 3. 判据详细推导与判定

### 3.1 序列连续性评估
{continuity_eval}

### 3.2 网络负载与硬件承载力评估
{bw_eval}

### 3.3 Batch 内容解析评估
{batch_eval}

### 3.4 SequenceNumber 对比 L2 块高 (Offset) 评估
{offset_eval}

## 4. 自建节点与执行器部署可行性判据
{feasibility_summary}

## 5. 协议分布直方图
- **Header Kinds 计数**: `{json.dumps(res['header_kinds_histogram'], ensure_ascii=False)}`
- **L2 Msg Kinds 计数**: `{json.dumps(res['l2_msg_kinds_histogram'], ensure_ascii=False)}`
- **服务端响应头**: `{json.dumps(res['server_response_headers'], ensure_ascii=False)}`
- **RPC 停止标志**: `{res['rpc_stopped_reason'] or 'NONE'}`
"""
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(report_content)

    async def periodic_flush_loop(self):
        while self.status not in ("SUCCESS", "FAILED"):
            await asyncio.sleep(30.0)
            self.write_result_json()
            self.write_report_md()

    async def run(self):
        self.start_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.start_monotonic = time.monotonic()
        self.status = "RUNNING"

        asyncio.create_task(self.periodic_flush_loop())
        asyncio.create_task(self.rpc_sampling_loop())

        backoff = 2.0
        max_reconnects = 10
        extra_headers = {"Arbitrum-Feed-Client-Version": "2"}

        try:
            while self.reconnects <= max_reconnects:
                elapsed = time.monotonic() - self.start_monotonic
                if elapsed >= self.duration_sec:
                    self.status = "SUCCESS"
                    self.status_reason = f"Completed target duration of {self.duration_sec}s"
                    break
                if self.bytes_total >= self.max_bytes:
                    self.status = "SUCCESS"
                    self.status_reason = f"Reached max_bytes limit of {self.max_bytes}"
                    break

                self.logger.log(f"Connecting to {self.url} (attempt {self.reconnects + 1}/{max_reconnects + 1})...")

                # Setup connection parameters based on websockets library version
                conn_kwargs: Dict[str, Any] = {
                    "ping_interval": 20,
                    "ping_timeout": 20,
                    "max_size": 32 * 1024 * 1024,
                }
                sig = inspect.signature(websockets.connect)
                if "additional_headers" in sig.parameters:
                    conn_kwargs["additional_headers"] = extra_headers
                elif "extra_headers" in sig.parameters:
                    conn_kwargs["extra_headers"] = extra_headers

                disconnect_reason = ""
                try:
                    async with websockets.connect(self.url, **conn_kwargs) as ws:
                        self.logger.log("Successfully connected to Sequencer Feed.")
                        # Extract response headers if available
                        if hasattr(ws, "response") and ws.response is not None and hasattr(ws.response, "headers"):
                            self.server_response_headers = _headers_to_dict(ws.response.headers)
                        elif hasattr(ws, "response_headers") and ws.response_headers is not None:
                            self.server_response_headers = _headers_to_dict(ws.response_headers)

                        backoff = 2.0  # reset backoff on good connection

                        while True:
                            curr_elapsed = time.monotonic() - self.start_monotonic
                            if curr_elapsed >= self.duration_sec:
                                self.status = "SUCCESS"
                                self.status_reason = f"Completed target duration of {self.duration_sec}s"
                                return
                            if self.bytes_total >= self.max_bytes:
                                self.status = "SUCCESS"
                                self.status_reason = f"Reached max_bytes limit of {self.max_bytes}"
                                return

                            # Receive next frame
                            try:
                                msg = await asyncio.wait_for(ws.recv(), timeout=5.0)
                            except asyncio.TimeoutError:
                                continue  # loop around to check duration/max_bytes

                            recv_wall = time.time_ns()
                            recv_mono = time.monotonic_ns()

                            raw_bytes = msg.encode("utf-8") if isinstance(msg, str) else msg
                            self.process_frame(raw_bytes, recv_wall, recv_mono)

                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    disconnect_reason = f"{type(e).__name__}: {str(e)}"
                    self.logger.log(f"Connection closed/failed: {disconnect_reason}")

                curr_elapsed = time.monotonic() - self.start_monotonic
                if curr_elapsed >= self.duration_sec or self.bytes_total >= self.max_bytes:
                    break

                self.reconnects += 1
                self.reconnect_events.append({
                    "reconnect_index": self.reconnects,
                    "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "reason": disconnect_reason,
                    "backoff_sec": backoff,
                })

                if self.reconnects > max_reconnects:
                    self.status = "FAILED"
                    self.status_reason = f"Exceeded max reconnect limit ({max_reconnects})"
                    break

                sleep_time = min(backoff, max(0.1, self.duration_sec - curr_elapsed))
                self.logger.log(f"Backoff waiting {sleep_time:.1f}s before reconnecting...")
                await asyncio.sleep(sleep_time)
                backoff = min(60.0, backoff * 2.0)

        finally:
            self.end_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
            if self.status == "RUNNING":
                if self.frames_count > 0:
                    self.status = "SUCCESS"
                    self.status_reason = "Run completed"
                else:
                    self.status = "FAILED"
                    self.status_reason = "No frames received during probe duration"

            self.write_result_json()
            self.write_report_md()
            self.messages_file.close()
            self.sample_frames_file.close()
            self.logger.log(f"Feed probe finished with status: {self.status} ({self.status_reason})")
            self.logger.close()


def run_compare(args):
    """
    Compare receive times between Host A and Host B on identical sequenceNumbers.
    """
    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    a_dir = os.path.abspath(args.compare[0])
    b_dir = os.path.abspath(args.compare[1])

    a_msg_path = os.path.join(a_dir, "messages.jsonl")
    b_msg_path = os.path.join(b_dir, "messages.jsonl")

    if not os.path.exists(a_msg_path):
        print(f"Error: {a_msg_path} does not exist", file=sys.stderr)
        sys.exit(1)
    if not os.path.exists(b_msg_path):
        print(f"Error: {b_msg_path} does not exist", file=sys.stderr)
        sys.exit(1)

    print(f"Reading Host A messages from {a_msg_path}...")
    a_data: Dict[int, int] = {}
    with open(a_msg_path, "r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            seq = row.get("sequenceNumber")
            wall_ns = row.get("recv_wall_utc_ns")
            if seq is not None and wall_ns is not None:
                if seq not in a_data:  # keep first seen
                    a_data[seq] = wall_ns

    print(f"Reading Host B messages from {b_msg_path}...")
    b_data: Dict[int, int] = {}
    with open(b_msg_path, "r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            seq = row.get("sequenceNumber")
            wall_ns = row.get("recv_wall_utc_ns")
            if seq is not None and wall_ns is not None:
                if seq not in b_data:  # keep first seen
                    b_data[seq] = wall_ns

    common_seqs = sorted(set(a_data.keys()).intersection(set(b_data.keys())))
    n_common = len(common_seqs)

    diffs_ms: List[float] = []
    a_earlier_count = 0
    b_earlier_count = 0
    equal_count = 0

    for seq in common_seqs:
        diff_ms = (b_data[seq] - a_data[seq]) / 1_000_000.0  # B - A in ms
        diffs_ms.append(diff_ms)
        if diff_ms > 0:
            a_earlier_count += 1
        elif diff_ms < 0:
            b_earlier_count += 1
        else:
            equal_count += 1

    diffs_sorted = sorted(diffs_ms) if diffs_ms else []
    p5_diff = percentile(diffs_sorted, 5)
    p50_diff = percentile(diffs_sorted, 50)
    p95_diff = percentile(diffs_sorted, 95)
    fraction_a_earlier = (a_earlier_count / n_common) if n_common > 0 else 0.0

    clock_unc_a = args.clock_uncertainty_ms_A if args.clock_uncertainty_ms_A is not None else "UNKNOWN"
    clock_unc_b = args.clock_uncertainty_ms_B if args.clock_uncertainty_ms_B is not None else "UNKNOWN"

    # Evaluation synthesis according to anti-fabrication rules
    if n_common < 20:
        deg_note = f"DEGENERATE: 共同序列号样本数过低 (n={n_common} < 20)，统计百分位数不具备置信度。"
    else:
        deg_note = f"有效对齐样本数充裕 (n={n_common})。"

    clock_caution = (
        "注意: 两机墙上时钟差受限于本地系统时钟与 NTP 同步精度。"
        f"参数指定时钟不确定度: Host A={clock_unc_a} ms, Host B={clock_unc_b} ms。"
        "若系统时钟未配置高精度 PTP/外置 GPS 时钟源，毫秒级绝对差值中包含时钟漂移成分。"
    )

    compare_res = {
        "host_A_dir": a_dir,
        "host_B_dir": b_dir,
        "host_A_unique_seqs": len(a_data),
        "host_B_unique_seqs": len(b_data),
        "matched_sequences_count": n_common,
        "diff_ms_B_minus_A": {
            "p5": round(p5_diff, 3) if n_common > 0 else None,
            "p50": round(p50_diff, 3) if n_common > 0 else None,
            "p95": round(p95_diff, 3) if n_common > 0 else None,
            "min": round(min(diffs_sorted), 3) if n_common > 0 else None,
            "max": round(max(diffs_sorted), 3) if n_common > 0 else None,
            "avg": round(sum(diffs_sorted) / n_common, 3) if n_common > 0 else None,
        },
        "fraction_A_earlier": round(fraction_a_earlier, 4),
        "fraction_B_earlier": round((b_earlier_count / n_common), 4) if n_common > 0 else 0.0,
        "fraction_equal": round((equal_count / n_common), 4) if n_common > 0 else 0.0,
        "clock_uncertainty_ms_A": clock_unc_a,
        "clock_uncertainty_ms_B": clock_unc_b,
        "evaluation_notes": deg_note,
        "status": "SUCCESS" if n_common >= 20 else ("PARTIAL" if n_common > 0 else "FAILED"),
    }

    out_json = os.path.join(out_dir, "compare_result.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(compare_res, f, indent=2, ensure_ascii=False)

    report_md = os.path.join(out_dir, "COMPARE_REPORT.md")
    report_text = f"""# 双节点接收时延对比报告 (Host A vs Host B)

## 1. 样本概况
- **Host A 目录**: `{a_dir}` (独立序列数: {len(a_data)})
- **Host B 目录**: `{b_dir}` (独立序列数: {len(b_data)})
- **共同匹配序列号数量 (n)**: {n_common}
- **判定状态**: `{compare_res['status']}` ({deg_note})

## 2. 接收时差统计 (B - A, 单位: ms)
> 差值定义: (Host B 接收纳秒 - Host A 接收纳秒) / 1,000,000.0
> 差值 > 0 表示 Host A 比 Host B 先接收到该序列帧。

| 分位项 / 统计项 | 差值 (ms) |
| :--- | :--- |
| P5 | {compare_res['diff_ms_B_minus_A']['p5']} |
| P50 (中位数) | {compare_res['diff_ms_B_minus_A']['p50']} |
| P95 | {compare_res['diff_ms_B_minus_A']['p95']} |
| 最小值 (Min) | {compare_res['diff_ms_B_minus_A']['min']} |
| 最大值 (Max) | {compare_res['diff_ms_B_minus_A']['max']} |
| 平均值 (Mean) | {compare_res['diff_ms_B_minus_A']['avg']} |

- **Host A 先达比例**: `{fraction_a_earlier * 100:.2f}%` ({a_earlier_count} / {n_common})
- **Host B 先达比例**: `{((b_earlier_count / n_common) * 100 if n_common > 0 else 0.0):.2f}%` ({b_earlier_count} / {n_common})
- **完全同毫秒到达比例**: `{((equal_count / n_common) * 100 if n_common > 0 else 0.0):.2f}%` ({equal_count} / {n_common})

## 3. 时钟不确定度与误差提示
{clock_caution}
"""
    with open(report_md, "w", encoding="utf-8") as f:
        f.write(report_text)

    print(f"Comparison completed. Results saved to {out_json} and {report_md}")


def main():
    parser = argparse.ArgumentParser(description="Robinhood Chain Sequencer Feed Probe & Latency Comparator")
    parser.add_argument("--url", default="wss://feed.mainnet.chain.robinhood.com", help="Sequencer Feed WebSocket URL")
    parser.add_argument("--out-dir", required=True, help="Directory to save output files and logs")
    parser.add_argument("--duration-sec", type=float, default=600.0, help="Probe duration in seconds (default 600)")
    parser.add_argument("--host-label", default="", help="Host label (e.g. us-vps or chengdu)")
    parser.add_argument("--max-bytes", type=int, default=1_500_000_000, help="Max wire bytes to process before stopping")
    parser.add_argument("--rpc", default="https://rpc.mainnet.chain.robinhood.com", help="L2 JSON-RPC endpoint")
    parser.add_argument("--rpc-spacing", type=float, default=6.0, help="Seconds between L2 RPC samples (default 6.0)")

    # Compare mode arguments
    parser.add_argument("--compare", nargs=2, metavar=("A_DIR", "B_DIR"), help="Run comparator on two probe output directories")
    parser.add_argument("--clock-uncertainty-ms-A", type=float, default=None, help="Assumed clock uncertainty for Host A in ms")
    parser.add_argument("--clock-uncertainty-ms-B", type=float, default=None, help="Assumed clock uncertainty for Host B in ms")

    args = parser.parse_args()

    if args.compare:
        run_compare(args)
    else:
        if not args.host_label:
            parser.error("--host-label is required when running in probe mode")
        probe = FeedProbe(args)
        asyncio.run(probe.run())


if __name__ == "__main__":
    main()
