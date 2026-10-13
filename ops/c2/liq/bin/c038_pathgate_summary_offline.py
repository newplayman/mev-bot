#!/usr/bin/env python3
"""
ops/c2/liq/bin/c038_pathgate_summary_offline.py

离线摘要回归校验脚本（只读离线回归，严禁作为生产修复）
读取既有 remote-second.stdout（或其他指定演练输出），映射 PASS 51/51/20/20/4833s，
对缺 JSON、破损、字段不符、或远端 rc!=0 严格 fail-closed。
"""

import argparse
import hashlib
import json
import os
import math
import sys
from pathlib import Path

DEFAULT_INPUT = Path("/Volumes/My Passport/Local-Migrations/codex-t2/liq/C038-L-PATHGATE-20261013/remote-second.stdout")
DEFAULT_OUT = Path("/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c038-feed-audit-20261013/pathgate-regression-summary.json")

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

def fail_closed(reason: str, out_path: Path = None, extra: dict = None) -> None:
    res = {
        "status": "FAIL",
        "verdict": "FAIL_CLOSED",
        "reason": reason,
        "is_offline_regression": True
    }
    if extra:
        res.update(extra)
    print(f"[FAIL-CLOSED] {reason}", file=sys.stderr)
    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=2, sort_keys=True)
            f.write("\n")
    sys.exit(2)

def main():
    parser = argparse.ArgumentParser(description="C038-L Pathgate Offline Summary Regression")
    parser.add_argument("--input", "-i", type=Path, default=DEFAULT_INPUT, help="Path to remote-second.stdout")
    parser.add_argument("--out", "-o", type=Path, default=DEFAULT_OUT, help="Path to output regression summary json")
    parser.add_argument("--ssh-rc", type=int, default=0, help="Simulated or observed remote SSH exit code (default: 0)")
    args = parser.parse_args()

    input_path: Path = args.input
    out_path: Path = args.out
    ssh_rc: int = args.ssh_rc

    # 1. 远端/进程 rc 检查
    if ssh_rc != 0:
        fail_closed(f"Remote ssh return code non-zero: {ssh_rc}", out_path=out_path)

    # 2. 文件存在性检查
    if not input_path.is_file():
        fail_closed(f"Input file not found: {input_path}", out_path=out_path)

    # 3. 计算 SHA256
    file_sha = sha256_file(input_path)

    # 4. JSON 解析检查
    raw_content = input_path.read_text(encoding="utf-8").strip()
    if not raw_content:
        fail_closed("Input file is empty", out_path=out_path, extra={"input_sha256": file_sha})

    # remote-second.stdout 可能包含多行，取最后一行有效 JSON
    last_line = raw_content.splitlines()[-1]
    try:
        data = json.loads(last_line)
    except json.JSONDecodeError as exc:
        fail_closed(f"Corrupted or invalid JSON: {exc}", out_path=out_path, extra={"input_sha256": file_sha})

    if not isinstance(data, dict):
        fail_closed("JSON root is not an object", out_path=out_path, extra={"input_sha256": file_sha})

    # 5. 关键断言与离线映射校验
    status = data.get("status")
    gate_count = data.get("gate_count")
    gate_pass = data.get("gate_pass")
    route_count = data.get("route_count")
    route_official_pass = data.get("route_official_pass")
    elapsed = data.get("elapsed_since_first_seconds")
    remote_returncode = data.get("returncode")
    signing = data.get("signing")
    broadcast = data.get("broadcast")
    ext_feed = data.get("external_feed_network")

    reasons = []
    if status != "PASS":
        reasons.append(f"status '{status}' != 'PASS'")
    if remote_returncode != 0:
        reasons.append(f"remote returncode {remote_returncode} != 0")
    if gate_count != 51 or gate_pass != 51:
        reasons.append(f"gate pass/count {gate_pass}/{gate_count} != 51/51")
    if route_count != 20 or route_official_pass != 20:
        reasons.append(f"route pass/count {route_official_pass}/{route_count} != 20/20")
    if type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 3900:
        reasons.append(f"elapsed {elapsed} < 3900s requirement")
    if signing is not False or broadcast is not False or ext_feed is not False:
        reasons.append(f"safety flag violated: signing={signing}, broadcast={broadcast}, external_feed={ext_feed}")

    expected_pins = {
        "manifest_sha256": "75893841209cb44d3a86ca69fdb8235fc1cac9141ac6a3885780982a9687d04c",
        "controller_sha256": "8c1b9a2d660cf04366a4388272b2f2e58548207da72de97c439057e115bb8da4",
        "config_sha256": "05ca8b4a6c44901abed088f60e106a2c1c996c08dc4483ee71e621b0dd10a8af",
        "fund_config_sha256": "cfbc91ded6a3d32f888d3040833ead54f794e523ed50926ac5745bc445e7d666",
        "runner_sha256": "139819a9a609f6d9771d31fc968e53f18f53984948a22905daff4556df5a7b76",
        "r040_sha256": "4e935986ce27694fcf037d76450897040dc3a275ce3e9036543278dce5c8bb25",
    }
    for key, expected in expected_pins.items():
        if data.get(key) != expected:
            reasons.append(f"frozen SHA mismatch: {key}")
    for key in ("config_sha_unchanged", "fund_sha_unchanged", "shared_journal_sha_unchanged"):
        if data.get(key) is not True:
            reasons.append(f"unchanged evidence missing/false: {key}")
    if data.get("key_opened") is not False:
        reasons.append("key_opened must be false")

    if reasons:
        fail_closed("; ".join(reasons), out_path=out_path, extra={"raw_data": data, "input_sha256": file_sha})

    # 6. 成功映射
    elapsed_int = int(elapsed)
    summary = {
        "status": "PASS",
        "verdict": "REHEARSAL_READY_OFFLINE_VERIFIED",
        "input_path": str(input_path),
        "input_sha256": file_sha,
        "gate_pass": gate_pass,
        "gate_count": gate_count,
        "route_official_pass": route_official_pass,
        "route_count": route_count,
        "elapsed_seconds": elapsed,
        "elapsed_seconds_rounded": elapsed_int,
        "mapping_tag": f"PASS{gate_pass}/{gate_count}/{route_official_pass}/{route_count}/{elapsed_int}s",
        "signing": signing,
        "broadcast": broadcast,
        "external_feed_network": ext_feed,
        "manifest_sha256": data.get("manifest_sha256"),
        "config_sha256": data.get("config_sha256"),
        "fund_config_sha256": data.get("fund_config_sha256"),
        "controller_sha256": data.get("controller_sha256"),
        "r040_sha256": data.get("r040_sha256"),
        "runner_sha256": data.get("runner_sha256"),
        "start_utc": data.get("start_utc"),
        "end_utc": data.get("end_utc"),
        "is_offline_regression": True,
        "notice": "Offline summary regression check only; not a production code fix."
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, sort_keys=True)
        f.write("\n")

    print(json.dumps({
        "status": "PASS",
        "mapping": summary["mapping_tag"],
        "summary_file": str(out_path),
        "input_sha256": file_sha
    }, sort_keys=True))
    sys.exit(0)

if __name__ == "__main__":
    main()
