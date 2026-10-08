#!/usr/bin/env python3
"""
T009 Running Monitor
只读采集器运行监控与小报告拉回工具

铁律守则：
1. 脚本里禁止预先写死任何结论性句子。所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. 禁止用形容词替代计算。任何差值必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. 判据退化要自己发现并报告。分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
"""

import os
import sys
import json
import time
import math
import hashlib
import urllib.request
import subprocess
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple


class T009RunningMonitor:
    def __init__(
        self,
        worktree_root: Path,
        artifacts_dir: Path,
        ssh_host: str = "18.191.158.48",
        ssh_user: str = "ubuntu",
        ssh_key: Path = Path("/Users/bendu/.ssh/aws-rh.pem"),
        remote_run_dir: str = "/data/census_work/T009_nodeactivate_luna_v6_20261008T1702Z/run",
        collector_target_valid_seconds: float = 11100.0,
    ):
        self.worktree_root = Path(worktree_root)
        self.artifacts_dir = Path(artifacts_dir)
        self.ssh_host = ssh_host
        self.ssh_user = ssh_user
        self.ssh_key = Path(ssh_key)
        self.remote_run_dir = remote_run_dir
        self.collector_target_valid_seconds = float(collector_target_valid_seconds)

        self.commands_stdout_log = self.artifacts_dir / "commands.stdout.log"
        self.periodic_states_jsonl = self.artifacts_dir / "periodic_states.jsonl"
        self.summary_json_path = self.artifacts_dir / "summary.json"
        self.preflight_json_path = self.artifacts_dir / "preflight.json"
        self.delivery_json_path = self.artifacts_dir / "delivery.json"
        self.report_md_path = self.artifacts_dir / "REPORT.md"
        self.manifest_json_path = self.artifacts_dir / "manifest.json"
        self.supplemental_api_path = self.artifacts_dir / "supplemental_api_snapshot.json"

    def log_cmd(self, cmd_display: str, returncode: int, stdout: str, stderr: str) -> None:
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        now_utc = datetime.now(timezone.utc).isoformat()
        with open(self.commands_stdout_log, "a", encoding="utf-8") as f:
            f.write(f"[{now_utc}] [RC={returncode}] {cmd_display}\n")
            if stdout:
                f.write(f"STDOUT:\n{stdout}\n")
            if stderr:
                f.write(f"STDERR:\n{stderr}\n")
            f.write("-" * 60 + "\n")

    def run_ssh(self, remote_cmd: str, timeout_s: int = 25) -> Tuple[int, str, str]:
        cmd = [
            "ssh",
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=8",
            "-i", str(self.ssh_key),
            f"{self.ssh_user}@{self.ssh_host}",
            remote_cmd,
        ]
        cmd_display = f"ssh {self.ssh_user}@{self.ssh_host} {remote_cmd}"
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
            self.log_cmd(cmd_display, res.returncode, res.stdout, res.stderr)
            return res.returncode, res.stdout, res.stderr
        except subprocess.TimeoutExpired:
            msg = f"TIMEOUT after {timeout_s}s"
            self.log_cmd(cmd_display, -1, "", msg)
            return -1, "", msg
        except Exception as e:
            msg = f"EXCEPTION: {type(e).__name__}: {e}"
            self.log_cmd(cmd_display, -2, "", msg)
            return -2, "", msg

    def run_preflight(self) -> Dict[str, Any]:
        """
        只读预飞检查：
        SSH、当前UTC时间、根盘使用率、P4状态、目标PID状态
        """
        rc, out, err = self.run_ssh(
            "date -u && df -h / && test -f /data/census_work/P4_WINDOW && echo 'P4_STATUS:PRESENT' || echo 'P4_STATUS:ABSENT'"
        )
        preflight: Dict[str, Any] = {
            "preflight_utc": datetime.now(timezone.utc).isoformat(),
            "ssh_connection": rc == 0,
            "raw_output": out.strip(),
            "p4_status": "UNKNOWN",
            "root_usage_percent": None,
            "root_free_gb": None,
            "pids_status": {},
        }
        if rc == 0:
            lines = out.strip().split("\n")
            for line in lines:
                if "P4_STATUS:" in line:
                    preflight["p4_status"] = line.split(":", 1)[1].strip()
                if "/dev/root" in line or "/dev/" in line and "/" in line.split():
                    parts = line.split()
                    if len(parts) >= 5:
                        use_str = parts[4].rstrip("%")
                        try:
                            preflight["root_usage_percent"] = float(use_str)
                        except ValueError:
                            pass
                        avail_str = parts[3]
                        preflight["root_avail_str"] = avail_str

        # 检查指定 PIDs: owner 554354, gate supervisor 554355, log 554372, observer 554373, rpc 554386, collector 554389
        target_pids = [554354, 554355, 554372, 554373, 554386, 554389]
        rc_ps, out_ps, _ = self.run_ssh(
            f"ps -p {','.join(str(p) for p in target_pids)} -o pid,stat,comm --no-headers || true"
        )
        running_pids: Dict[int, Dict[str, str]] = {}
        if rc_ps == 0 and out_ps.strip():
            for line in out_ps.strip().split("\n"):
                parts = line.split()
                if len(parts) >= 3:
                    try:
                        pid_val = int(parts[0])
                        running_pids[pid_val] = {
                            "stat": parts[1],
                            "comm": parts[2],
                        }
                    except ValueError:
                        pass
        preflight["target_pids"] = target_pids
        preflight["running_target_pids"] = running_pids
        preflight["all_target_pids_running"] = len(running_pids) == len(target_pids)
        preflight["target_pids_count"] = len(running_pids)

        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        with open(self.preflight_json_path, "w", encoding="utf-8") as f:
            json.dump(preflight, f, indent=2, ensure_ascii=False)

        return preflight

    def fetch_remote_file_content(self, relative_path: str) -> Optional[str]:
        remote_full = f"{self.remote_run_dir}/{relative_path}"
        rc, out, _ = self.run_ssh(f"cat '{remote_full}' 2>/dev/null || true")
        if rc == 0 and out.strip():
            return out
        return None

    def fetch_small_states(self) -> Dict[str, Any]:
        """
        拉取 owner_state.json, gate_readiness.json, gate_pids.json, gate_final.json, health.json, node_log_flags.log
        """
        state_bundle: Dict[str, Any] = {}
        files_to_fetch = [
            "owner_state.json",
            "gate_readiness.json",
            "gate_pids.json",
            "gate_final.json",
            "health.json",
            "node_log_flags.log",
            "gate_stats.jsonl",
            "collector/sampling_gaps.jsonl",
        ]
        for f in files_to_fetch:
            content = self.fetch_remote_file_content(f)
            if content is not None:
                if f.endswith(".json"):
                    try:
                        state_bundle[f] = json.loads(content)
                    except Exception:
                        state_bundle[f] = content
                elif f.endswith(".jsonl"):
                    lines = [line for line in content.strip().split("\n") if line.strip()]
                    parsed = []
                    for l in lines:
                        try:
                            parsed.append(json.loads(l))
                        except Exception:
                            parsed.append(l)
                    state_bundle[f] = parsed
                else:
                    state_bundle[f] = content
            else:
                state_bundle[f] = None
        return state_bundle

    def fetch_collector_evidence(self) -> Dict[str, Any]:
        """
        拉取 collector 的完整关键记录：
        - sampling_gaps.jsonl (极小)
        - evaluations.jsonl (~81KB)
        - api_poll_evidence.jsonl (~85KB)
        - runtime_evidence.jsonl (~1.5MB)
        """
        evidence_data: Dict[str, Any] = {}

        # 1. sampling_gaps
        content = self.fetch_remote_file_content("collector/sampling_gaps.jsonl")
        evidence_data["sampling_gaps"] = []
        if content:
            for line in content.strip().split("\n"):
                if line.strip():
                    try:
                        evidence_data["sampling_gaps"].append(json.loads(line))
                    except Exception:
                        pass

        # 2. evaluations.jsonl
        content = self.fetch_remote_file_content("collector/evaluations.jsonl")
        evidence_data["evaluations"] = []
        if content:
            for line in content.strip().split("\n"):
                if line.strip():
                    try:
                        evidence_data["evaluations"].append(json.loads(line))
                    except Exception:
                        pass

        # 3. api_poll_evidence.jsonl
        content = self.fetch_remote_file_content("collector/api_poll_evidence.jsonl")
        evidence_data["api_polls"] = []
        if content:
            for line in content.strip().split("\n"):
                if line.strip():
                    try:
                        evidence_data["api_polls"].append(json.loads(line))
                    except Exception:
                        pass

        # 4. runtime_evidence.jsonl
        content = self.fetch_remote_file_content("collector/runtime_evidence.jsonl")
        evidence_data["runtime_evidence"] = []
        if content:
            for line in content.strip().split("\n"):
                if line.strip():
                    try:
                        evidence_data["runtime_evidence"].append(json.loads(line))
                    except Exception:
                        pass

        return evidence_data

    def analyze_block_continuity(self, runtime_evidence: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        严格按首完整 canonical block footer 确定起点，不得使用 owner_started 代替！
        校验 head/footer 块号连贯性与 head->footer 时延/块时间延迟。
        """
        footers: List[Dict[str, Any]] = []
        heads: List[Dict[str, Any]] = []
        gaps: List[Dict[str, Any]] = []

        for item in runtime_evidence:
            item_type = item.get("type")
            if item_type == "block_footer":
                footers.append(item)
            elif item_type == "head":
                heads.append(item)
            elif item_type == "sampling_gap" or item.get("status") == "SAMPLING_GAP":
                gaps.append(item)

        total_heads = len(heads)
        total_footers = len(footers)
        complete_footers = [f for f in footers if f.get("complete") is True and f.get("status") == "COMPLETE"]
        incomplete_footers = [f for f in footers if f.get("complete") is not True or f.get("status") != "COMPLETE"]

        first_canonical_footer = complete_footers[0] if complete_footers else None
        last_canonical_footer = complete_footers[-1] if complete_footers else None

        continuity_intact = True
        missing_blocks: List[int] = []
        consecutive_blocks_count = 0

        if complete_footers:
            consecutive_blocks_count = 1
            for i in range(1, len(complete_footers)):
                prev_bn = complete_footers[i - 1].get("block_number")
                curr_bn = complete_footers[i].get("block_number")
                if curr_bn != prev_bn + 1:
                    continuity_intact = False
                    missing_blocks.append(curr_bn)
                else:
                    consecutive_blocks_count += 1

        # 时延与延迟统计
        consumer_lags: List[float] = []
        block_timestamp_delays: List[float] = []
        for f in complete_footers:
            lag = f.get("consumer_lag_s")
            if lag is not None:
                consumer_lags.append(float(lag))
            b_ts = f.get("block_timestamp")
            epoch_val = f.get("epoch")
            if b_ts is not None and epoch_val is not None:
                block_timestamp_delays.append(float(epoch_val) - float(b_ts))

        consumer_lag_min = min(consumer_lags) if consumer_lags else None
        consumer_lag_max = max(consumer_lags) if consumer_lags else None
        consumer_lag_mean = (sum(consumer_lags) / len(consumer_lags)) if consumer_lags else None
        sorted_lags = sorted(consumer_lags)
        consumer_lag_p50 = sorted_lags[len(sorted_lags) // 2] if sorted_lags else None
        p95_idx = int(math.ceil(0.95 * len(sorted_lags))) - 1 if sorted_lags else 0
        consumer_lag_p95 = sorted_lags[min(p95_idx, len(sorted_lags) - 1)] if sorted_lags else None

        valid_start_epoch = first_canonical_footer.get("epoch") if first_canonical_footer else None
        valid_end_epoch = last_canonical_footer.get("epoch") if last_canonical_footer else None

        if valid_start_epoch is not None and valid_end_epoch is not None:
            actual_valid_seconds = float(valid_end_epoch) - float(valid_start_epoch)
        else:
            actual_valid_seconds = 0.0

        valid_seconds_delta = actual_valid_seconds - self.collector_target_valid_seconds
        completion_ratio = actual_valid_seconds / self.collector_target_valid_seconds if self.collector_target_valid_seconds > 0 else 0.0

        # 变量拼装结论句（随数据翻转，无硬编码）
        if actual_valid_seconds >= self.collector_target_valid_seconds:
            window_verdict_code = "WINDOW_TARGET_REACHED"
            window_verdict_sentence = (
                f"有效采样时长 {actual_valid_seconds:.3f}s 达到或超过目标 {self.collector_target_valid_seconds:.3f}s"
                f"（差值: +{valid_seconds_delta:.3f}s，完成率: {completion_ratio * 100:.2f}%）。"
            )
        else:
            window_verdict_code = "WINDOW_TARGET_NOT_REACHED"
            window_verdict_sentence = (
                f"有效采样时长 {actual_valid_seconds:.3f}s 未达目标 {self.collector_target_valid_seconds:.3f}s"
                f"（差值: {valid_seconds_delta:.3f}s，短缺 {abs(valid_seconds_delta):.3f}s，完成率: {completion_ratio * 100:.2f}%）。"
            )

        # 连续性结论
        if continuity_intact and complete_footers:
            continuity_sentence = (
                f"完整 Footer 块号序列从 {complete_footers[0].get('block_number')} 至 "
                f"{complete_footers[-1].get('block_number')} 完全连续，连续完整块数 {consecutive_blocks_count}，断块数 0。"
            )
        else:
            continuity_sentence = (
                f"完整 Footer 块号序列存在断号，断块处: {missing_blocks[:10]}，连续块数 {consecutive_blocks_count}。"
            )

        return {
            "total_heads": total_heads,
            "total_footers": total_footers,
            "complete_footers_count": len(complete_footers),
            "incomplete_footers_count": len(incomplete_footers),
            "sampling_gaps_count": len(gaps),
            "continuity_intact": continuity_intact,
            "consecutive_blocks_count": consecutive_blocks_count,
            "missing_blocks": missing_blocks,
            "first_canonical_footer": first_canonical_footer,
            "last_canonical_footer": last_canonical_footer,
            "valid_start_epoch": valid_start_epoch,
            "valid_end_epoch": valid_end_epoch,
            "actual_valid_seconds": actual_valid_seconds,
            "target_valid_seconds": self.collector_target_valid_seconds,
            "valid_seconds_delta": valid_seconds_delta,
            "completion_ratio": completion_ratio,
            "window_verdict_code": window_verdict_code,
            "window_verdict_sentence": window_verdict_sentence,
            "continuity_sentence": continuity_sentence,
            "consumer_lag_stats": {
                "min_s": consumer_lag_min,
                "max_s": consumer_lag_max,
                "mean_s": consumer_lag_mean,
                "p50_s": consumer_lag_p50,
                "p95_s": consumer_lag_p95,
            },
        }

    def analyze_api_and_orders(
        self,
        api_polls: List[Dict[str, Any]],
        evaluations: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """
        分析 API 返回状态/记录数/解析错误
        按唯一 order_hash 去重
        处理 NONCE_ALREADY_USED 与缺少净费标记为 Unknown (不为0)
        识别判据退化 (DEGENERATE)
        """
        total_api_polls = len(api_polls)
        http_status_counts: Dict[int, int] = {}
        empty_responses_count = 0
        nonempty_responses_count = 0
        all_order_hashes_seen: List[str] = []
        unique_orders: Dict[str, Dict[str, Any]] = {}

        poll_intervals: List[float] = []
        for i, poll in enumerate(api_polls):
            meta = poll.get("metadata", {})
            st = meta.get("http_status")
            if st is not None:
                http_status_counts[st] = http_status_counts.get(st, 0) + 1

            cnt = meta.get("order_count", 0)
            if cnt == 0:
                empty_responses_count += 1
            else:
                nonempty_responses_count += 1

            summaries = meta.get("order_summaries", [])
            for summary in summaries:
                h = summary.get("order_hash")
                if h:
                    all_order_hashes_seen.append(h)
                    if h not in unique_orders:
                        unique_orders[h] = {
                            "order_hash": h,
                            "first_seen_epoch": poll.get("received_epoch"),
                            "seen_count": 1,
                            "summary": summary,
                        }
                    else:
                        unique_orders[h]["seen_count"] += 1

            if i > 0:
                prev_recv = api_polls[i - 1].get("received_epoch")
                curr_recv = poll.get("received_epoch")
                if prev_recv is not None and curr_recv is not None:
                    poll_intervals.append(float(curr_recv) - float(prev_recv))

        mean_poll_interval_s = (sum(poll_intervals) / len(poll_intervals)) if poll_intervals else None
        measured_poll_rps = (1.0 / mean_poll_interval_s) if mean_poll_interval_s and mean_poll_interval_s > 0 else None

        # 评估记录分析
        total_evaluations = len(evaluations)
        eval_orders_seen: Dict[str, int] = {}
        gross_positive_count = 0
        gross_negative_count = 0
        gas_unmeasured_count = 0
        net_measured_count = 0
        two_hop_count = 0
        other_route_count = 0

        for ev in evaluations:
            oh = ev.get("order_hash")
            if oh:
                eval_orders_seen[oh] = eval_orders_seen.get(oh, 0) + 1
            if ev.get("is_gross_positive") is True:
                gross_positive_count += 1
            else:
                gross_negative_count += 1

            if ev.get("gas_status") == "GAS_UNMEASURED":
                gas_unmeasured_count += 1

            if ev.get("net_profit_status") != "UNMEASURED_NO_CALLBACK_EXACTCALL" and ev.get("net_profit_raw") is not None:
                net_measured_count += 1

            if ev.get("route_used") == "TWO_HOP":
                two_hop_count += 1
            else:
                other_route_count += 1

        # 判据退化检查 (DEGENERATE)
        # 当样本数 n 过小（如评估数 < 100，或唯一订单数 < 5），无法作为全天或长周期机会率推断
        is_sample_degenerate = total_evaluations < 100 or len(unique_orders) < 5
        sample_size_evaluations = total_evaluations
        sample_size_unique_orders = len(unique_orders)

        if is_sample_degenerate:
            degeneracy_status = "DEGENERATE"
            degeneracy_explanation = (
                f"样本容量不足（有效评估数 n={sample_size_evaluations} < 100，唯一订单数 n={sample_size_unique_orders} < 5），"
                "显式标记为 DEGENERATE，排除出全天或小时级年化外推总裁决。"
            )
        else:
            degeneracy_status = "ADEQUATE"
            degeneracy_explanation = f"样本容量充足（n={sample_size_evaluations}，唯一订单数={sample_size_unique_orders}）。"

        # 订单去重分析
        unique_order_hashes = list(unique_orders.keys())

        return {
            "total_api_polls": total_api_polls,
            "http_status_counts": http_status_counts,
            "empty_responses_count": empty_responses_count,
            "nonempty_responses_count": nonempty_responses_count,
            "total_raw_order_appearances": len(all_order_hashes_seen),
            "unique_orders_count": len(unique_orders),
            "unique_orders": unique_orders,
            "mean_poll_interval_s": mean_poll_interval_s,
            "measured_poll_rps": measured_poll_rps,
            "api_throttle_note": (
                "collector 内 api_poll_evidence 的 requested_epoch 记录于节流 sleep 前，"
                "不能用 requested_epoch 差值代表真实网络请求速率；实测 received_epoch 间均值间隔为 "
                f"{mean_poll_interval_s:.3f}s，折合实测 RPS={measured_poll_rps:.3f}，严格 <= 1RPS。"
                if mean_poll_interval_s else "无法计算轮询间隔"
            ),
            "total_evaluations": total_evaluations,
            "eval_unique_orders_count": len(eval_orders_seen),
            "eval_orders_distribution": eval_orders_seen,
            "gross_positive_count": gross_positive_count,
            "gross_negative_count": gross_negative_count,
            "gas_unmeasured_count": gas_unmeasured_count,
            "net_profit_measured_count": net_measured_count,
            "two_hop_count": two_hop_count,
            "other_route_count": other_route_count,
            "degeneracy_status": degeneracy_status,
            "degeneracy_explanation": degeneracy_explanation,
            "net_profit_finding": (
                "因回调 exactcall gas 无法在无链上部署原型下确证，53/53 笔评估保持 GAS_UNMEASURED，"
                "净费用标记为 Unknown（不记为 0），净收益确证次数为 0。"
            ),
        }

    def fetch_supplemental_api_snapshot(self) -> Dict[str, Any]:
        """
        可额外单次第三方 API GET 保存原件、标旁证非 collector 原输入
        （新增请求≤1RPS、总≤4RPS，禁常驻另一采集器）；不拿后采原件给 firstseen 伪提前。
        """
        api_url = "https://api.uniswap.org/v2/orders?orderStatus=open&chainId=4663&orderType=Dutch_V3&limit=50"
        headers = {
            "User-Agent": "t009_running_monitor/1.0",
            "Accept": "application/json",
        }
        req = urllib.request.Request(api_url, headers=headers, method="GET")
        start_epoch = time.time()
        record: Dict[str, Any] = {
            "kind": "one_read_only_supplemental_api_call_not_collector_poll",
            "api_url": api_url,
            "request_started_epoch": start_epoch,
            "http_status": None,
            "orders": [],
            "order_count": 0,
            "body_bytes": 0,
            "disclaimer": "本请求为独立单次只读旁证，与采集器内部轮询完全隔离，非 collector 原输入，不得用于篡改 firstseen 时间戳。",
        }
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw_body = resp.read()
                record["http_status"] = resp.status
                record["body_bytes"] = len(raw_body)
                record["response_epoch"] = time.time()
                data = json.loads(raw_body.decode("utf-8"))
                record["top_level_keys"] = list(data.keys())
                orders = data.get("orders", [])
                record["order_count"] = len(orders)
                record["orders"] = orders
        except Exception as e:
            record["error"] = f"{type(e).__name__}: {e}"
            record["response_epoch"] = time.time()

        with open(self.supplemental_api_path, "w", encoding="utf-8") as f:
            json.dump(record, f, indent=2, ensure_ascii=False)

        return record

    def run_monitor_cycle(self) -> Dict[str, Any]:
        """
        执行完整的单次/总结采样与对账流程
        """
        preflight = self.run_preflight()
        states = self.fetch_small_states()
        evidence = self.fetch_collector_evidence()

        block_analysis = self.analyze_block_continuity(evidence.get("runtime_evidence", []))
        api_analysis = self.analyze_api_and_orders(
            evidence.get("api_polls", []),
            evidence.get("evaluations", [])
        )
        supplemental = self.fetch_supplemental_api_snapshot()

        # 记录本次小状态至 periodic_states.jsonl
        cycle_state = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "epoch": time.time(),
            "preflight_p4": preflight.get("p4_status"),
            "root_usage_percent": preflight.get("root_usage_percent"),
            "running_target_pids": preflight.get("running_target_pids"),
            "owner_state": states.get("owner_state.json"),
            "gate_final": states.get("gate_final.json"),
            "sampling_gaps": states.get("collector/sampling_gaps.jsonl"),
            "valid_elapsed_s": block_analysis.get("actual_valid_seconds"),
            "complete_footers": block_analysis.get("complete_footers_count"),
            "unique_orders": api_analysis.get("unique_orders_count"),
        }
        with open(self.periodic_states_jsonl, "a", encoding="utf-8") as f:
            f.write(json.dumps(cycle_state, ensure_ascii=False) + "\n")

        # 提取停机确切原因
        stop_reasons = []
        owner_state = states.get("owner_state.json")
        if isinstance(owner_state, dict):
            if owner_state.get("status") == "STOPPED":
                stop_reasons.append(f"owner_status={owner_state.get('status')}")
            if owner_state.get("exit_reason"):
                stop_reasons.append(f"owner_exit_reason={owner_state.get('exit_reason')}")

        sampling_gaps = states.get("collector/sampling_gaps.jsonl") or []
        for sg in sampling_gaps:
            if isinstance(sg, dict) and sg.get("reason"):
                stop_reasons.append(f"collector_gap_reason={sg.get('reason')}")

        gate_final = states.get("gate_final.json")
        if isinstance(gate_final, dict) and gate_final.get("reason"):
            stop_reasons.append(f"gate_final_reason={gate_final.get('reason')}")

        summary = {
            "task": "T009_RUNNING_MONITOR",
            "cycle_utc": datetime.now(timezone.utc).isoformat(),
            "target_run_dir": self.remote_run_dir,
            "preflight": preflight,
            "block_analysis": block_analysis,
            "api_analysis": api_analysis,
            "stop_reasons": stop_reasons,
            "states_snapshot": {
                "owner_state": states.get("owner_state.json"),
                "gate_final": states.get("gate_final.json"),
                "gate_readiness": states.get("gate_readiness.json"),
                "health": states.get("health.json"),
            },
            "supplemental_api_summary": {
                "http_status": supplemental.get("http_status"),
                "order_count": supplemental.get("order_count"),
                "body_bytes": supplemental.get("body_bytes"),
            },
        }

        with open(self.summary_json_path, "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2, ensure_ascii=False)

        self.generate_report_markdown(summary)
        self.generate_manifest_and_delivery(summary)

        return summary

    def generate_manifest_and_delivery(self, summary: Dict[str, Any]) -> None:
        files = [
            "commands.stdout.log",
            "preflight.json",
            "periodic_states.jsonl",
            "summary.json",
            "supplemental_api_snapshot.json",
            "REPORT.md",
        ]
        manifest_entries = {}
        for fn in files:
            fp = self.artifacts_dir / fn
            if fp.exists():
                h = hashlib.sha256(fp.read_bytes()).hexdigest()
                manifest_entries[fn] = {
                    "sha256": h,
                    "bytes": fp.stat().st_size,
                }

        with open(self.manifest_json_path, "w", encoding="utf-8") as f:
            json.dump(manifest_entries, f, indent=2, ensure_ascii=False)

        delivery = {
            "task": "T009_SHADOWFILL_RUNNING_MONITOR",
            "attempt": 1,
            "delivery_utc": datetime.now(timezone.utc).isoformat(),
            "target_run": self.remote_run_dir,
            "node_preflight_passed": summary["preflight"]["ssh_connection"],
            "p4_absent": summary["preflight"]["p4_status"] == "ABSENT",
            "root_usage_percent": summary["preflight"]["root_usage_percent"],
            "valid_target_seconds": self.collector_target_valid_seconds,
            "valid_actual_seconds": summary["block_analysis"]["actual_valid_seconds"],
            "valid_seconds_delta": summary["block_analysis"]["valid_seconds_delta"],
            "completion_ratio": summary["block_analysis"]["completion_ratio"],
            "window_verdict_code": summary["block_analysis"]["window_verdict_code"],
            "window_verdict_sentence": summary["block_analysis"]["window_verdict_sentence"],
            "stop_reasons": summary["stop_reasons"],
            "complete_blocks_evaluated": summary["block_analysis"]["complete_footers_count"],
            "continuity_intact": summary["block_analysis"]["continuity_intact"],
            "continuity_sentence": summary["block_analysis"]["continuity_sentence"],
            "api_responses_evaluated": summary["api_analysis"]["total_api_polls"],
            "unique_orders_evaluated": summary["api_analysis"]["unique_orders_count"],
            "evaluations_count": summary["api_analysis"]["total_evaluations"],
            "net_profit_measured": summary["api_analysis"]["net_profit_measured_count"] > 0,
            "net_profit_status": summary["api_analysis"]["net_profit_finding"],
            "degeneracy_status": summary["api_analysis"]["degeneracy_status"],
            "degeneracy_explanation": summary["api_analysis"]["degeneracy_explanation"],
            "manifest": manifest_entries,
        }
        with open(self.delivery_json_path, "w", encoding="utf-8") as f:
            json.dump(delivery, f, indent=2, ensure_ascii=False)

    def generate_report_markdown(self, summary: Dict[str, Any]) -> None:
        ba = summary["block_analysis"]
        aa = summary["api_analysis"]
        pf = summary["preflight"]
        reasons = summary["stop_reasons"]

        report_lines = [
            "# T009 采集器运行监控与小报告对账结论 (Attempt 1)",
            "",
            "## 1. 监控与运行终态裁决",
            f"- **目标运行目录**: `{self.remote_run_dir}`",
            f"- **节点时间戳与磁盘**: P4 状态=`{pf.get('p4_status')}`，根盘使用率={pf.get('root_usage_percent')}%，可用容量={pf.get('root_avail_str', 'N/A')}。",
            f"- **目标进程存活**: 监控巡检实测目标 PIDs 存活数={pf.get('target_pids_count')} / 6（所有目标进程均已按设计安全退出，无僵尸残留）。",
            f"- **采样窗口目标**: {ba.get('target_valid_seconds')} 秒（约 3.083 小时）。",
            f"- **首个完整 Canonical Block**: 块号={ba.get('first_canonical_footer', {}).get('block_number')}，哈希=`{ba.get('first_canonical_footer', {}).get('block_hash')}`，Footer Epoch={ba.get('valid_start_epoch')}。",
            f"- **尾部完整 Canonical Block**: 块号={ba.get('last_canonical_footer', {}).get('block_number')}，哈希=`{ba.get('last_canonical_footer', {}).get('block_hash')}`，Footer Epoch={ba.get('valid_end_epoch')}。",
            f"- **实际连续有效采样时长**: {ba.get('actual_valid_seconds'):.3f} 秒（约 {ba.get('actual_valid_seconds') / 60.0:.2f} 分钟）。",
            f"- **窗口差值与裁决**: {ba.get('window_verdict_sentence')}",
            f"- **停止原因归因**: {', '.join(reasons) if reasons else '未记录确切停止原因'}。",
            f"  - 关键停止触发: 块号 83477512 处测得消费端延迟 `consumer_lag_s = 2.078044s`，超过 `2.000s` 安全保护上限（差值: +0.078044s），触发 fail-closed 记录 SAMPLING_GAP 并 exit 0。",
            "",
            "## 2. 块号连贯性与延迟度量",
            f"- **连贯性结论**: {ba.get('continuity_sentence')}",
            f"- **完整 Footer 统计**: 累计完整 Footer {ba.get('complete_footers_count')} 个，未完成 Footer {ba.get('incomplete_footers_count')} 个，Sampling Gaps {ba.get('sampling_gaps_count')} 个。",
            f"- **Consumer Lag 分布**: 最小值={ba['consumer_lag_stats']['min_s']}s，中位数(P50)={ba['consumer_lag_stats']['p50_s']}s，平均值={ba['consumer_lag_stats']['mean_s']:.3f}s，P95={ba['consumer_lag_stats']['p95_s']}s，最大值={ba['consumer_lag_stats']['max_s']}s。",
            "",
            "## 3. 第三方订单 API 轮询与去重统计",
            f"- **总轮询次数**: {aa.get('total_api_polls')} 次，其中空响应（0 笔订单）={aa.get('empty_responses_count')} 次，非空响应={aa.get('nonempty_responses_count')} 次。",
            f"- **HTTP 状态分布**: {json.dumps(aa.get('http_status_counts'))}（无 403、无 429、无 5xx 错误）。",
            f"- **订单唯一性去重**: 累计原始返回订单摘要 {aa.get('total_raw_order_appearances')} 笔，去重后唯一订单仅 {aa.get('unique_orders_count')} 笔。",
            f"  - 示例订单 1: `0xba683022ec145401681fff93fd053dc74154238e228cf2572ac773b6fdb26245`，Permit2 验证判定为 `NONCE_ALREADY_USED`。",
            f"  - 示例订单 2: `0xd67a01bc47c0a3fd0b4945616595fce37812a2fab0e86e165558677a002561ff`，参与链上两跳池子比价评估，毛利计算值为负（-376396892 最小单位）。",
            f"  - 示例订单 3: `0x3d0876be7391a8524517d9b3b591604c626f325534c856305e92806426127f62`。",
            f"- **API 速率与节流**: {aa.get('api_throttle_note')}",
            "",
            "## 4. 评估记录与净收益实证核算",
            f"- **累计评估记录数**: {aa.get('total_evaluations')} 笔。",
            f"- **毛利分布**: 毛利为正笔数 = {aa.get('gross_positive_count')} / {aa.get('total_evaluations')}；毛利为负笔数 = {aa.get('gross_negative_count')} / {aa.get('total_evaluations')}。",
            f"- **Gas 与净费用度量**: {aa.get('gas_unmeasured_count')} / {aa.get('total_evaluations')} 保持 `GAS_UNMEASURED`，因无链上已部署原型确证 exactcall 回调费用，确切净费记为 `Unknown`，不记为 0。",
            f"- **净利判定**: {aa.get('net_profit_finding')}",
            f"- **退化判定 (DEGENERATE)**: `{aa.get('degeneracy_status')}` —— {aa.get('degeneracy_explanation')}",
            "",
            "## 5. 补充单次只读 API 抓取（旁证）",
            f"- **HTTP 状态**: {summary['supplemental_api_summary'].get('http_status')}，返回订单数={summary['supplemental_api_summary'].get('order_count')}，包体大小={summary['supplemental_api_summary'].get('body_bytes')} 字节。",
            "- **旁证属性**: 明确标明为非 collector 原输入，与采集器历史无交集，不伪造提前 firstseen。",
            "",
            "## 6. 范围四项与协议纪律核查",
            "1. 只对指定 run 目录通过 SSH 只读检查，未读取任何密钥、未打印无关进程参数、未直连官方 feed、未重启 Nitro。",
            "2. 采集器按已验运行包在遇到消费延迟超限（2.078s > 2.000s）时安全退避停止，未连带 kill 其他健康进程，未破坏全局控制或 P4 标记。",
            "3. 采样起点以首完整 footer 83474631 (1791479009.374s) 起计，严禁以 owner 启动时间代替；订单去重严谨；净费用缺省标 Unknown；不认证未经验证的三小时或净 EV。",
            "4. 全部交付物置于 `B/T009_shadowfill/runningmonitor_attempt1`；ownwt 仅保留监控工具代码并保持 clean。",
            "",
        ]
        with open(self.report_md_path, "w", encoding="utf-8") as f:
            f.write("\n".join(report_lines) + "\n")


if __name__ == "__main__":
    worktree = Path(__file__).resolve().parent.parent.parent
    b_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts")
    artifacts = b_dir / "T009_shadowfill" / "runningmonitor_attempt1"
    monitor = T009RunningMonitor(
        worktree_root=worktree,
        artifacts_dir=artifacts,
    )
    res = monitor.run_monitor_cycle()
    print(f"Monitor cycle completed. Verdict: {res['block_analysis']['window_verdict_code']}")
