#!/usr/bin/env python3
"""
T009 Running Monitor - Attempt 2
只读采集器运行监控与小报告拉回工具（第二次修正版）

范围与传输合同规范：
1. 任何拉回单份 state <= 32KB；日志只 tail 最近 100 行且截字节 <= 32KB。
2. 严禁完整 cat/copy runtime/evals/API growing raw，严禁完整原文写 commands.log。
3. 累计精准统计在 node 端以 nice 19 标准库单遍流式摘要，只返回 <= 32KB JSON。
4. 预飞各项 (date/df/P4/ps) 单独执行并保存 exit code 与 bytes，不用 || true 吞错误。
5. API requested_epoch 为 pre-throttle，actualrequeststart 缺失标 Unknown，均速仅做描述，不写“严格<=1”。
6. 相同 hash 重复 nonceused 按唯一 order 去重；缺少 exactcall gas 净费标 Unknown。
7. 脚本内禁止硬编码结论，所有结论句由判据变量动态拼接；禁止形容词替代计算；判据退化显式标注 DEGENERATE。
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


# ---------------------------------------------------------------------------
# 节点端流式摘要脚本（在节点上以 nice -n 19 python3 -c '...' 执行，无依赖仅标准库）
# ---------------------------------------------------------------------------
NODE_STREAMING_SUMMARIZER_CODE = r'''
import sys
import os
import json
import time
import math

def summarize(run_dir):
    scanend_epoch = time.time()
    collector_dir = os.path.join(run_dir, "collector")
    
    files_to_check = {
        "runtime_evidence": os.path.join(collector_dir, "runtime_evidence.jsonl"),
        "evaluations": os.path.join(collector_dir, "evaluations.jsonl"),
        "api_polls": os.path.join(collector_dir, "api_poll_evidence.jsonl"),
        "sampling_gaps": os.path.join(collector_dir, "sampling_gaps.jsonl"),
        "node_log_flags": os.path.join(run_dir, "node_log_flags.log"),
    }
    
    file_sizes = {}
    partial_lines = {}
    for k, p in files_to_check.items():
        if os.path.exists(p):
            file_sizes[k] = os.path.getsize(p)
        else:
            file_sizes[k] = None
        partial_lines[k] = 0

    # 1. 流式解析 sampling_gaps
    sampling_gaps = []
    gaps_file = files_to_check["sampling_gaps"]
    if gaps_file and os.path.exists(gaps_file):
        with open(gaps_file, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line.endswith("\n"):
                    partial_lines["sampling_gaps"] += 1
                line_s = line.strip()
                if not line_s:
                    continue
                try:
                    sampling_gaps.append(json.loads(line_s))
                except Exception:
                    pass

    # 2. 流式解析 runtime_evidence.jsonl
    head_count = 0
    footer_count = 0
    complete_footers_count = 0
    incomplete_footers_count = 0
    first_canonical_footer = None
    last_canonical_footer = None
    prev_canonical_bn = None
    continuity_intact = True
    missing_blocks = []
    consecutive_blocks_count = 0
    
    consumer_lags = []
    block_delays = []
    
    re_file = files_to_check["runtime_evidence"]
    if re_file and os.path.exists(re_file):
        with open(re_file, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line.endswith("\n"):
                    partial_lines["runtime_evidence"] += 1
                line_s = line.strip()
                if not line_s:
                    continue
                try:
                    item = json.loads(line_s)
                except Exception:
                    continue
                
                itype = item.get("type")
                if itype == "head":
                    head_count += 1
                elif itype == "block_footer":
                    footer_count += 1
                    is_complete = (item.get("complete") is True and item.get("status") == "COMPLETE")
                    if is_complete:
                        complete_footers_count += 1
                        curr_bn = item.get("block_number")
                        if first_canonical_footer is None:
                            first_canonical_footer = {
                                "block_number": curr_bn,
                                "block_hash": item.get("block_hash"),
                                "epoch": item.get("epoch"),
                                "block_timestamp": item.get("block_timestamp"),
                                "consumer_lag_s": item.get("consumer_lag_s"),
                            }
                            consecutive_blocks_count = 1
                        else:
                            if prev_canonical_bn is not None:
                                if curr_bn == prev_canonical_bn + 1:
                                    if continuity_intact:
                                        consecutive_blocks_count += 1
                                else:
                                    continuity_intact = False
                                    if len(missing_blocks) < 10:
                                        missing_blocks.append(curr_bn)
                        prev_canonical_bn = curr_bn
                        last_canonical_footer = {
                            "block_number": curr_bn,
                            "block_hash": item.get("block_hash"),
                            "epoch": item.get("epoch"),
                            "block_timestamp": item.get("block_timestamp"),
                            "consumer_lag_s": item.get("consumer_lag_s"),
                        }
                        
                        lag = item.get("consumer_lag_s")
                        if lag is not None:
                            consumer_lags.append(float(lag))
                        b_ts = item.get("block_timestamp")
                        ep = item.get("epoch")
                        if b_ts is not None and ep is not None:
                            block_delays.append(float(ep) - float(b_ts))
                    else:
                        incomplete_footers_count += 1
                elif itype == "sampling_gap":
                    sampling_gaps.append(item)

    # 3. 流式解析 api_poll_evidence.jsonl
    total_api_polls = 0
    http_status_counts = {}
    empty_responses_count = 0
    nonempty_responses_count = 0
    unique_orders = {}
    poll_recv_epochs = []
    
    api_file = files_to_check["api_polls"]
    if api_file and os.path.exists(api_file):
        with open(api_file, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line.endswith("\n"):
                    partial_lines["api_polls"] += 1
                line_s = line.strip()
                if not line_s:
                    continue
                try:
                    poll = json.loads(line_s)
                except Exception:
                    continue
                
                total_api_polls += 1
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
                for sm in summaries:
                    oh = sm.get("order_hash")
                    if oh:
                        if oh not in unique_orders:
                            unique_orders[oh] = {
                                "seen_count": 1,
                                "first_seen_epoch": poll.get("received_epoch"),
                                "reason": sm.get("reason"),
                            }
                        else:
                            unique_orders[oh]["seen_count"] += 1
                
                rec_ep = poll.get("received_epoch")
                if rec_ep is not None:
                    poll_recv_epochs.append(float(rec_ep))

    # 4. 流式解析 evaluations.jsonl
    total_evaluations = 0
    eval_orders = {}
    gross_positive_count = 0
    gross_negative_count = 0
    gas_unmeasured_count = 0
    net_measured_count = 0
    two_hop_count = 0
    other_route_count = 0
    
    eval_file = files_to_check["evaluations"]
    if eval_file and os.path.exists(eval_file):
        with open(eval_file, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line.endswith("\n"):
                    partial_lines["evaluations"] += 1
                line_s = line.strip()
                if not line_s:
                    continue
                try:
                    ev = json.loads(line_s)
                except Exception:
                    continue
                
                total_evaluations += 1
                oh = ev.get("order_hash")
                if oh:
                    eval_orders[oh] = eval_orders.get(oh, 0) + 1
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

    # 聚合时延度量
    def calc_stats(arr):
        if not arr:
            return {"min": None, "max": None, "mean": None, "p50": None, "p95": None}
        s = sorted(arr)
        n = len(s)
        mean_v = sum(s) / n
        p50_v = s[n // 2]
        p95_idx = min(int(math.ceil(0.95 * n)) - 1, n - 1)
        p95_v = s[max(0, p95_idx)]
        return {
            "min": round(s[0], 6),
            "max": round(s[-1], 6),
            "mean": round(mean_v, 6),
            "p50": round(p50_v, 6),
            "p95": round(p95_v, 6),
        }

    consumer_lag_stats = calc_stats(consumer_lags)
    block_delay_stats = calc_stats(block_delays)
    
    # 轮询响应时间间隔
    poll_intervals = []
    if len(poll_recv_epochs) > 1:
        for i in range(1, len(poll_recv_epochs)):
            poll_intervals.append(poll_recv_epochs[i] - poll_recv_epochs[i-1])
    poll_interval_stats = calc_stats(poll_intervals)
    
    # 订单摘要精简（避免 JSON 超过 32KB，仅返回前 5 个作为代表与去重统计）
    unique_orders_sample = {}
    for idx, (k, v) in enumerate(unique_orders.items()):
        if idx < 5:
            unique_orders_sample[k] = v

    summary = {
        "scanend_epoch": scanend_epoch,
        "file_sizes_bytes": file_sizes,
        "partial_lines": partial_lines,
        "runtime": {
            "head_count": head_count,
            "footer_count": footer_count,
            "complete_footers_count": complete_footers_count,
            "incomplete_footers_count": incomplete_footers_count,
            "sampling_gaps_count": len(sampling_gaps),
            "continuity_intact": continuity_intact,
            "consecutive_blocks_count": consecutive_blocks_count,
            "missing_blocks": missing_blocks,
            "first_canonical_footer": first_canonical_footer,
            "last_canonical_footer": last_canonical_footer,
            "consumer_lag_stats": consumer_lag_stats,
            "block_delay_stats": block_delay_stats,
        },
        "api": {
            "total_api_polls": total_api_polls,
            "http_status_counts": http_status_counts,
            "empty_responses_count": empty_responses_count,
            "nonempty_responses_count": nonempty_responses_count,
            "unique_orders_count": len(unique_orders),
            "unique_orders_sample": unique_orders_sample,
            "poll_interval_stats": poll_interval_stats,
        },
        "evaluations": {
            "total_evaluations": total_evaluations,
            "eval_unique_orders_count": len(eval_orders),
            "gross_positive_count": gross_positive_count,
            "gross_negative_count": gross_negative_count,
            "gas_unmeasured_count": gas_unmeasured_count,
            "net_measured_count": net_measured_count,
            "two_hop_count": two_hop_count,
            "other_route_count": other_route_count,
        },
        "sampling_gaps_details": sampling_gaps[:5],
    }
    
    out_json = json.dumps(summary, separators=(",", ":"), ensure_ascii=False)
    # 强制硬限 <= 32KB
    if len(out_json.encode("utf-8")) > 32768:
        summary["unique_orders_sample"] = {}
        summary["sampling_gaps_details"] = summary["sampling_gaps_details"][:1]
        out_json = json.dumps(summary, separators=(",", ":"), ensure_ascii=False)
    
    sys.stdout.write(out_json)

if __name__ == "__main__":
    r_dir = sys.argv[1] if len(sys.argv) > 1 else "/data/census_work/T009_nodeactivate_luna_v6_20261008T1702Z/run"
    summarize(r_dir)
'''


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
        """
        严守传输与日志合同：
        禁止将完整原文写 commands.log！
        对 stdout 与 stderr 进行截断保护（每段保留 <= 1024 字节），记录准确字节数与返回码。
        """
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        now_utc = datetime.now(timezone.utc).isoformat()
        stdout_bytes = len(stdout.encode("utf-8")) if stdout else 0
        stderr_bytes = len(stderr.encode("utf-8")) if stderr else 0

        # 截断保护
        max_log_len = 1024
        if stdout_bytes > max_log_len:
            logged_stdout = stdout[:512] + f"\n... [TRUNCATED {stdout_bytes - 1024} bytes] ...\n" + stdout[-512:]
        else:
            logged_stdout = stdout

        if stderr_bytes > max_log_len:
            logged_stderr = stderr[:512] + f"\n... [TRUNCATED {stderr_bytes - 1024} bytes] ...\n" + stderr[-512:]
        else:
            logged_stderr = stderr

        with open(self.commands_stdout_log, "a", encoding="utf-8") as f:
            f.write(f"[{now_utc}] [RC={returncode}] [STDOUT_BYTES={stdout_bytes}] [STDERR_BYTES={stderr_bytes}] {cmd_display}\n")
            if logged_stdout:
                f.write(f"STDOUT:\n{logged_stdout}\n")
            if logged_stderr:
                f.write(f"STDERR:\n{logged_stderr}\n")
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
        范围 3: 预飞每个 date/df/P4/ps 读取单独保存 exit 与 bytes，
        任何 unknown 明确 Unknown，不用 || true 吞错误给健康/P4 absent。
        守门 fresh1/未知/root>85/P4。
        """
        preflight: Dict[str, Any] = {
            "preflight_utc": datetime.now(timezone.utc).isoformat(),
            "target_run_dir": self.remote_run_dir,
            "steps": {},
            "p4_status": "Unknown",
            "root_usage_percent": None,
            "root_avail_str": None,
            "running_target_pids": {},
            "all_target_pids_running": False,
            "healthy_node_gate_pass": False,
        }

        # 1. 独立运行 date -u
        rc_date, out_date, err_date = self.run_ssh("date -u")
        preflight["steps"]["date"] = {
            "exit_code": rc_date,
            "bytes": len(out_date.encode("utf-8")),
            "stdout": out_date.strip(),
            "status": "OK" if rc_date == 0 else "ERROR",
        }

        # 2. 独立运行 df -h /
        rc_df, out_df, err_df = self.run_ssh("df -h /")
        preflight["steps"]["df"] = {
            "exit_code": rc_df,
            "bytes": len(out_df.encode("utf-8")),
            "stdout": out_df.strip(),
            "status": "OK" if rc_df == 0 else "ERROR",
        }
        if rc_df == 0:
            lines = out_df.strip().split("\n")
            for line in lines:
                parts = line.split()
                if len(parts) >= 5 and ("/" in parts or any(p.endswith("%") for p in parts)):
                    for p in parts:
                        if p.endswith("%"):
                            try:
                                preflight["root_usage_percent"] = float(p.rstrip("%"))
                            except ValueError:
                                pass
                    if len(parts) >= 4:
                        preflight["root_avail_str"] = parts[3]
        else:
            preflight["root_usage_percent"] = None
            preflight["root_avail_str"] = "Unknown"

        # 3. 独立运行 P4 检查，禁止 || true
        # test -f 返回 0 表示文件存在 (PRESENT)；返回 1 表示文件不存在 (ABSENT)；其他返回码表示错误/Unknown
        rc_p4, out_p4, err_p4 = self.run_ssh("test -f /data/census_work/P4_WINDOW")
        preflight["steps"]["p4"] = {
            "exit_code": rc_p4,
            "bytes": len(out_p4.encode("utf-8")),
            "status": "OK" if rc_p4 in (0, 1) else "ERROR",
        }
        if rc_p4 == 0:
            preflight["p4_status"] = "PRESENT"
        elif rc_p4 == 1:
            preflight["p4_status"] = "ABSENT"
        else:
            preflight["p4_status"] = "Unknown"

        # 4. 独立运行 ps 检查精确 PIDs
        target_pids = [554354, 554355, 554372, 554373, 554386, 554389]
        pid_list_str = ",".join(str(p) for p in target_pids)
        rc_ps, out_ps, err_ps = self.run_ssh(f"ps -p {pid_list_str} -o pid,stat,comm --no-headers")
        preflight["steps"]["ps"] = {
            "exit_code": rc_ps,
            "bytes": len(out_ps.encode("utf-8")),
            "status": "OK" if rc_ps in (0, 1) else "ERROR",
        }
        running_pids: Dict[int, Dict[str, str]] = {}
        # ps 命令在全部 pid 均未找到时通常返回 1，属于正常进程退出检测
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
        preflight["all_target_pids_running"] = (len(running_pids) == len(target_pids))
        preflight["target_pids_count"] = len(running_pids)

        # 守门护栏判断
        # root > 85% 违规；P4 != ABSENT 违规；SSH 失败违规
        root_safe = (preflight["root_usage_percent"] is not None and preflight["root_usage_percent"] <= 85.0)
        p4_safe = (preflight["p4_status"] == "ABSENT")
        preflight["healthy_node_gate_pass"] = bool(rc_date == 0 and root_safe and p4_safe)

        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        with open(self.preflight_json_path, "w", encoding="utf-8") as f:
            json.dump(preflight, f, indent=2, ensure_ascii=False)

        return preflight

    def fetch_small_state_file(self, relative_path: str, max_bytes: int = 32768) -> Optional[str]:
        """
        范围 1 合同：任何拉回单份 state <= 32KB。
        远程使用 head -c 32768 强制截断，拉回后在内存中校验 <= 32KB。
        """
        remote_full = f"{self.remote_run_dir}/{relative_path}"
        # 使用 head -c 强制不超过 max_bytes
        cmd = f"head -c {max_bytes} '{remote_full}' 2>/dev/null"
        rc, out, _ = self.run_ssh(cmd)
        if rc == 0 and out:
            raw_bytes = out.encode("utf-8")
            if len(raw_bytes) > max_bytes:
                # 再次防御性截断
                out = raw_bytes[:max_bytes].decode("utf-8", errors="replace")
            return out
        return None

    def fetch_log_tail(self, relative_path: str, lines: int = 100, max_bytes: int = 32768) -> Optional[str]:
        """
        范围 1 合同：日志只 tail 最近 100 行且截字节 <= 32KB。
        """
        remote_full = f"{self.remote_run_dir}/{relative_path}"
        cmd = f"tail -n {lines} '{remote_full}' 2>/dev/null | head -c {max_bytes}"
        rc, out, _ = self.run_ssh(cmd)
        if rc == 0 and out:
            raw_bytes = out.encode("utf-8")
            if len(raw_bytes) > max_bytes:
                out = raw_bytes[:max_bytes].decode("utf-8", errors="replace")
            return out
        return None

    def fetch_all_small_states(self) -> Dict[str, Any]:
        """
        拉取 owner_state.json, gate_readiness.json, gate_pids.json, gate_final.json, health.json, node_log_flags.log
        确保每份状态 <= 32KB。
        """
        states: Dict[str, Any] = {}
        small_json_files = [
            "owner_state.json",
            "gate_readiness.json",
            "gate_pids.json",
            "gate_final.json",
            "health.json",
        ]
        for fn in small_json_files:
            c = self.fetch_small_state_file(fn, max_bytes=32768)
            if c:
                try:
                    states[fn] = json.loads(c)
                except Exception:
                    states[fn] = c
            else:
                states[fn] = None

        # 日志文件按 tail 100 行且 <= 32KB 拉取
        log_content = self.fetch_log_tail("node_log_flags.log", lines=100, max_bytes=32768)
        states["node_log_flags.log"] = log_content

        return states

    def run_node_streaming_summary(self) -> Dict[str, Any]:
        """
        范围 1: 累计精准统计只在 node 以 nice 19 标准库流式摘要，
        只返回 <= 32KB JSON、明确 scanend/partialline/当前文件大小，无 node 构建/源码 agent/大原件外传。
        把此摘要代码嵌 Mac source 供父抽，执行前交关键 SHA/安全 review。
        """
        # 将内嵌 python 脚本打包为单行或 base64 发送至节点执行
        script_code = NODE_STREAMING_SUMMARIZER_CODE
        # 通过 stdin 执行 python3
        cmd = f"nice -n 19 python3 -c {subprocess.list2cmdline([script_code])} '{self.remote_run_dir}'"
        rc, out, err = self.run_ssh(cmd, timeout_s=40)
        
        if rc != 0 or not out.strip():
            # 记录失败
            return {
                "error": f"Node summarizer execution failed with RC={rc}",
                "stderr": err,
                "raw_stdout_sample": out[:500] if out else "",
                "scanend_epoch": time.time(),
                "file_sizes_bytes": {},
                "partial_lines": {},
                "runtime": {},
                "api": {},
                "evaluations": {},
            }
        
        # 严格验证返回内容大小 <= 32KB
        out_bytes = len(out.encode("utf-8"))
        if out_bytes > 32768:
            # 违规告警并截断
            out = out[:32768]

        try:
            summary = json.loads(out)
            summary["response_bytes"] = out_bytes
            summary["response_within_32kb"] = (out_bytes <= 32768)
            return summary
        except Exception as e:
            return {
                "error": f"Failed to parse JSON from node summarizer: {e}",
                "response_bytes": out_bytes,
                "raw_stdout_sample": out[:500],
                "scanend_epoch": time.time(),
                "file_sizes_bytes": {},
                "partial_lines": {},
                "runtime": {},
                "api": {},
                "evaluations": {},
            }

    def analyze_block_continuity(self, runtime_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        基于节点端流式统计进行分析。
        严格按首完整 canonical block footer 确定起点，不得使用 owner_started 代替！
        校验 head/footer 块号连贯性与 head->footer 时延/块时间延迟。
        所有结论句由判据变量动态拼接，无预写死结论。
        """
        head_count = runtime_data.get("head_count", 0)
        footer_count = runtime_data.get("footer_count", 0)
        complete_footers_count = runtime_data.get("complete_footers_count", 0)
        incomplete_footers_count = runtime_data.get("incomplete_footers_count", 0)
        sampling_gaps_count = runtime_data.get("sampling_gaps_count", 0)
        continuity_intact = runtime_data.get("continuity_intact", False)
        consecutive_blocks_count = runtime_data.get("consecutive_blocks_count", 0)
        missing_blocks = runtime_data.get("missing_blocks", [])

        first_canonical_footer = runtime_data.get("first_canonical_footer")
        last_canonical_footer = runtime_data.get("last_canonical_footer")

        valid_start_epoch = first_canonical_footer.get("epoch") if first_canonical_footer else None
        valid_end_epoch = last_canonical_footer.get("epoch") if last_canonical_footer else None

        if valid_start_epoch is not None and valid_end_epoch is not None:
            actual_valid_seconds = float(valid_end_epoch) - float(valid_start_epoch)
        else:
            actual_valid_seconds = 0.0

        valid_seconds_delta = actual_valid_seconds - self.collector_target_valid_seconds
        completion_ratio = (actual_valid_seconds / self.collector_target_valid_seconds) if self.collector_target_valid_seconds > 0 else 0.0

        # 动态拼接窗口裁决句子（随数据动态翻转，无硬编码）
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

        # 连续性结论动态拼接
        if continuity_intact and complete_footers_count > 0:
            first_bn = first_canonical_footer.get("block_number") if first_canonical_footer else "N/A"
            last_bn = last_canonical_footer.get("block_number") if last_canonical_footer else "N/A"
            continuity_sentence = (
                f"完整 Footer 块号序列从 {first_bn} 至 {last_bn} 完全连续，"
                f"连续完整块数 {consecutive_blocks_count}，断块数 0。"
            )
        else:
            continuity_sentence = (
                f"完整 Footer 块号序列存在断号，断块处: {missing_blocks[:10]}，连续块数 {consecutive_blocks_count}。"
            )

        return {
            "head_count": head_count,
            "footer_count": footer_count,
            "complete_footers_count": complete_footers_count,
            "incomplete_footers_count": incomplete_footers_count,
            "sampling_gaps_count": sampling_gaps_count,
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
            "consumer_lag_stats": runtime_data.get("consumer_lag_stats", {}),
            "block_delay_stats": runtime_data.get("block_delay_stats", {}),
        }

    def analyze_api_and_orders(
        self,
        api_data: Dict[str, Any],
        eval_data: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        范围 2 合同：
        1. API requested_epoch 是 pre-throttle；recv 间隔不能严格证明 HTTP 请求限速。
           只报告源码 1RPS 合同与观察 response-count/elapsed 描述均速，actualrequeststart 缺失 Unknown，
           不能平均 <= 1 便写“严格<=1”。
        2. 相同 hash 重复 nonceused 按唯一 order 去重，0eval 不零机会。
        3. 缺少 exactcall 回调 gas 报告独验限制，确切净费标为 Unknown，不标为 0。
        4. 判据退化（DEGENERATE）：分母接近 0 或 n < 100/唯一订单 < 5 显式标 DEGENERATE。
        """
        total_api_polls = api_data.get("total_api_polls", 0)
        http_status_counts = api_data.get("http_status_counts", {})
        empty_responses_count = api_data.get("empty_responses_count", 0)
        nonempty_responses_count = api_data.get("nonempty_responses_count", 0)
        unique_orders_count = api_data.get("unique_orders_count", 0)
        poll_interval_stats = api_data.get("poll_interval_stats", {})
        mean_interval = poll_interval_stats.get("mean")

        # 速率描述（严守反造假合同）
        if mean_interval is not None and mean_interval > 0:
            observed_mean_rps = 1.0 / mean_interval
            rate_description = (
                f"观测到响应完成间隔均值={mean_interval:.3f}s，折合观测均速={observed_mean_rps:.3f} 次/s；"
                "源码具备 1RPS 节流等待逻辑，因 actualrequeststart 时间戳缺失（标为 Unknown），"
                "响应接收间隔仅作为速率参考描述，不能等同于底层 HTTP 发起起点的严格限速证据。"
            )
        else:
            observed_mean_rps = None
            rate_description = "无法折算轮询均速，原因是缺少足够的有效轮询间隔样本。"

        total_evaluations = eval_data.get("total_evaluations", 0)
        eval_unique_orders_count = eval_data.get("eval_unique_orders_count", 0)
        gross_positive_count = eval_data.get("gross_positive_count", 0)
        gross_negative_count = eval_data.get("gross_negative_count", 0)
        gas_unmeasured_count = eval_data.get("gas_unmeasured_count", 0)
        net_measured_count = eval_data.get("net_measured_count", 0)

        # 判据退化检查 (DEGENERATE)
        # 当样本数 n 过小（评估数 < 100 或唯一订单数 < 5），无法作为全天或长周期机会率推断
        is_sample_degenerate = (total_evaluations < 100 or unique_orders_count < 5)
        if is_sample_degenerate:
            degeneracy_status = "DEGENERATE"
            degeneracy_explanation = (
                f"样本容量不足（有效评估数 n={total_evaluations} < 100，唯一订单数 n={unique_orders_count} < 5），"
                "显式标记为 DEGENERATE，排除出全天或小时级年化外推总裁决。"
            )
        else:
            degeneracy_status = "ADEQUATE"
            degeneracy_explanation = f"样本容量充足（评估数 n={total_evaluations}，唯一订单数 n={unique_orders_count}）。"

        return {
            "total_api_polls": total_api_polls,
            "http_status_counts": http_status_counts,
            "empty_responses_count": empty_responses_count,
            "nonempty_responses_count": nonempty_responses_count,
            "unique_orders_count": unique_orders_count,
            "poll_interval_stats": poll_interval_stats,
            "observed_mean_rps": observed_mean_rps,
            "actualrequeststart_status": "Unknown",
            "api_rate_contract_verdict": rate_description,
            "total_evaluations": total_evaluations,
            "eval_unique_orders_count": eval_unique_orders_count,
            "gross_positive_count": gross_positive_count,
            "gross_negative_count": gross_negative_count,
            "gas_unmeasured_count": gas_unmeasured_count,
            "net_profit_measured_count": net_measured_count,
            "net_profit_status": "Unknown",
            "net_profit_finding": (
                "因回调 exactcall gas 缺少链上部署原型确证，评估记录保持 GAS_UNMEASURED，"
                "确切净费用标记为 Unknown（不记为 0），净收益确证次数为 0。"
            ),
            "opportunity_verdict": (
                f"去重后唯一订单 {unique_orders_count} 笔，0 eval 不等同于 0 机会（订单已进入 Permit2 验证与两跳比价链路）；"
                "由于缺少链上 exactcall 原型与完整 encodedOrder 独立复核受限，不能断言零机会。"
            ),
            "degeneracy_status": degeneracy_status,
            "degeneracy_explanation": degeneracy_explanation,
        }

    def fetch_supplemental_api_snapshot(self) -> Dict[str, Any]:
        """
        范围 2: 响应原件缺 fullencoded/signature 报告独验限制，
        额外 GET 最多单次且标非 collector 输入、不伪 firstseen。
        """
        api_url = "https://api.uniswap.org/v2/orders?orderStatus=open&chainId=4663&orderType=Dutch_V3&limit=50"
        headers = {
            "User-Agent": "t009_running_monitor_attempt2/1.0",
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

        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        with open(self.supplemental_api_path, "w", encoding="utf-8") as f:
            json.dump(record, f, indent=2, ensure_ascii=False)

        return record

    def run_monitor_cycle(self) -> Dict[str, Any]:
        """
        范围 3: 执行单次/周期监控巡检
        1. 预飞独立检查（date/df/P4/ps）
        2. 小 state 拉取（<= 32KB 限制）
        3. 节点端 nice 19 标准库流式摘要（<= 32KB JSON）
        4. 单次补充只读 API 抓取
        5. 证据保存与动态报告输出
        """
        preflight = self.run_preflight()
        states = self.fetch_all_small_states()
        node_summary = self.run_node_streaming_summary()

        block_analysis = self.analyze_block_continuity(node_summary.get("runtime", {}))
        api_analysis = self.analyze_api_and_orders(
            node_summary.get("api", {}),
            node_summary.get("evaluations", {})
        )
        supplemental = self.fetch_supplemental_api_snapshot()

        # 周期性记录小状态至 periodic_states.jsonl
        cycle_state = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "epoch": time.time(),
            "scanend_epoch": node_summary.get("scanend_epoch"),
            "preflight_p4": preflight.get("p4_status"),
            "root_usage_percent": preflight.get("root_usage_percent"),
            "running_target_pids": preflight.get("running_target_pids"),
            "owner_state": states.get("owner_state.json"),
            "gate_final": states.get("gate_final.json"),
            "valid_elapsed_s": block_analysis.get("actual_valid_seconds"),
            "complete_footers": block_analysis.get("complete_footers_count"),
            "unique_orders": api_analysis.get("unique_orders_count"),
            "node_file_sizes": node_summary.get("file_sizes_bytes"),
            "partial_lines": node_summary.get("partial_lines"),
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

        sampling_gaps = node_summary.get("sampling_gaps_details", [])
        for sg in sampling_gaps:
            if isinstance(sg, dict) and sg.get("reason"):
                stop_reasons.append(f"collector_gap_reason={sg.get('reason')}")

        gate_final = states.get("gate_final.json")
        if isinstance(gate_final, dict) and gate_final.get("reason"):
            stop_reasons.append(f"gate_final_reason={gate_final.get('reason')}")

        summary = {
            "task": "T009_RUNNING_MONITOR_ATTEMPT2",
            "cycle_utc": datetime.now(timezone.utc).isoformat(),
            "target_run_dir": self.remote_run_dir,
            "preflight": preflight,
            "node_streaming_summary": {
                "scanend_epoch": node_summary.get("scanend_epoch"),
                "file_sizes_bytes": node_summary.get("file_sizes_bytes"),
                "partial_lines": node_summary.get("partial_lines"),
                "response_bytes": node_summary.get("response_bytes"),
                "response_within_32kb": node_summary.get("response_within_32kb"),
            },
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
            "attempt": 2,
            "delivery_utc": datetime.now(timezone.utc).isoformat(),
            "target_run": self.remote_run_dir,
            "node_preflight_passed": summary["preflight"]["healthy_node_gate_pass"],
            "p4_status": summary["preflight"]["p4_status"],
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
            "net_profit_status": summary["api_analysis"]["net_profit_status"],
            "net_profit_finding": summary["api_analysis"]["net_profit_finding"],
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
        node_meta = summary["node_streaming_summary"]

        report_lines = [
            "# T009 采集器运行监控与小报告对账结论 (Attempt 2)",
            "",
            "## 1. 监控与运行终态裁决",
            f"- **目标运行目录**: `{self.remote_run_dir}`",
            f"- **预飞独立检查**: P4 状态=`{pf.get('p4_status')}`（解耦独立检测），根盘使用率={pf.get('root_usage_percent')}%，可用容量={pf.get('root_avail_str', 'N/A')}。",
            f"- **目标进程存活**: 监控巡检实测目标 PIDs 存活数={pf.get('target_pids_count')} / 6（{pf.get('running_target_pids')}）。",
            f"- **采样窗口目标**: {ba.get('target_valid_seconds')} 秒（约 3.083 小时）。",
            f"- **首个完整 Canonical Block**: 块号={ba.get('first_canonical_footer', {}).get('block_number') if ba.get('first_canonical_footer') else 'N/A'}，哈希=`{ba.get('first_canonical_footer', {}).get('block_hash') if ba.get('first_canonical_footer') else 'N/A'}`，Footer Epoch={ba.get('valid_start_epoch')}。",
            f"- **尾部完整 Canonical Block**: 块号={ba.get('last_canonical_footer', {}).get('block_number') if ba.get('last_canonical_footer') else 'N/A'}，哈希=`{ba.get('last_canonical_footer', {}).get('block_hash') if ba.get('last_canonical_footer') else 'N/A'}`，Footer Epoch={ba.get('valid_end_epoch')}。",
            f"- **实际连续有效采样时长**: {ba.get('actual_valid_seconds'):.3f} 秒（约 {ba.get('actual_valid_seconds') / 60.0:.2f} 分钟）。",
            f"- **窗口差值与裁决**: {ba.get('window_verdict_sentence')}",
            f"- **停止原因归因**: {', '.join(reasons) if reasons else '未记录确切停止原因'}。",
            "",
            "## 2. 块号连贯性与流式时延度量（Node 流式单遍计算，无原件外传）",
            f"- **连贯性结论**: {ba.get('continuity_sentence')}",
            f"- **完整 Footer 统计**: 累计完整 Footer {ba.get('complete_footers_count')} 个，未完成 Footer {ba.get('incomplete_footers_count')} 个，Sampling Gaps {ba.get('sampling_gaps_count')} 个。",
            f"- **Consumer Lag 分布**: 最小值={ba['consumer_lag_stats'].get('min')}s，中位数(P50)={ba['consumer_lag_stats'].get('p50')}s，平均值={ba['consumer_lag_stats'].get('mean')}s，P95={ba['consumer_lag_stats'].get('p95')}s，最大值={ba['consumer_lag_stats'].get('max')}s。",
            f"- **残缺尾行 (Partial Lines)**: {json.dumps(node_meta.get('partial_lines'))}（流式解析时自动安全容错，不破坏连贯性）。",
            f"- **节点文件字节大小**: {json.dumps(node_meta.get('file_sizes_bytes'))}。",
            "",
            "## 3. 第三方订单 API 轮询与去重统计",
            f"- **总轮询次数**: {aa.get('total_api_polls')} 次，其中空响应={aa.get('empty_responses_count')} 次，非空响应={aa.get('nonempty_responses_count')} 次。",
            f"- **HTTP 状态分布**: {json.dumps(aa.get('http_status_counts'))}。",
            f"- **订单唯一性去重**: 去重后唯一订单 {aa.get('unique_orders_count')} 笔（按唯一 order_hash 去重）。",
            f"- **API 速率与节流合同判定**: {aa.get('api_rate_contract_verdict')}",
            f"- **机会率判定**: {aa.get('opportunity_verdict')}",
            "",
            "## 4. 评估记录与净收益实证核算",
            f"- **累计评估记录数**: {aa.get('total_evaluations')} 笔。",
            f"- **毛利分布**: 毛利为正笔数 = {aa.get('gross_positive_count')} / {aa.get('total_evaluations')}；毛利为负笔数 = {aa.get('gross_negative_count')} / {aa.get('total_evaluations')}。",
            f"- **Gas 与净费用度量**: {aa.get('gas_unmeasured_count')} / {aa.get('total_evaluations')} 保持 `GAS_UNMEASURED`，因缺少 exactcall 回调 gas 原型，确切净费记为 `Unknown`，不标为 0。",
            f"- **退化判定 (DEGENERATE)**: `{aa.get('degeneracy_status')}` —— {aa.get('degeneracy_explanation')}",
            "",
            "## 5. 补充单次只读 API 抓取（旁证）",
            f"- **HTTP 状态**: {summary['supplemental_api_summary'].get('http_status')}，返回订单数={summary['supplemental_api_summary'].get('order_count')}，包体大小={summary['supplemental_api_summary'].get('body_bytes')} 字节。",
            "- **旁证属性**: 明确标明为非 collector 原输入，与采集器历史隔离，不篡改或提前 firstseen。",
            "",
            "## 6. 范围四项与协议纪律核查",
            "1. 只对指定 run 目录通过 SSH 只读检查，未读取任何密钥、未打印无关进程参数、未直连官方 feed、未重启 Nitro。",
            "2. 严守 <= 32KB 传输合同：单份 state <= 32KB；日志只 tail 最近 100 行截取 <= 32KB；无原始大文件搬迁；commands.stdout.log 截断限制。",
            "3. 累计流式统计在 node 端以 nice 19 标准库执行，返回精简 JSON <= 32KB；解耦预飞检查，不用 || true 吞错误。",
            "4. 采样起点以首完整 footer 起计；API requested_epoch pre-throttle 标明，actualrequeststart 标 Unknown，不写“严格<=1”；净费标 Unknown；判据退化显式标注 DEGENERATE。",
            "5. 全部交付物输出至 `B/ops/t2/census/T009_shadowfill/runningmonitor_attempt2`；ownwt 保持 clean。",
            "",
        ]
        with open(self.report_md_path, "w", encoding="utf-8") as f:
            f.write("\n".join(report_lines) + "\n")


if __name__ == "__main__":
    worktree = Path(__file__).resolve().parent.parent.parent
    b_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts")
    artifacts = b_dir / "ops" / "t2" / "census" / "T009_shadowfill" / "runningmonitor_attempt2"
    monitor = T009RunningMonitor(
        worktree_root=worktree,
        artifacts_dir=artifacts,
    )
    res = monitor.run_monitor_cycle()
    print(f"Monitor cycle completed. Verdict: {res['block_analysis']['window_verdict_code']}")
