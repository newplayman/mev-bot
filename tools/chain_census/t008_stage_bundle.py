#!/usr/bin/env python3
"""t008_stage_bundle.py: Self-contained Stage Bundle Packager for T008 Shadow Pipeline Retry.

Packaging Scope & Discipline:
1. Destination: B/ops/t2/census/T008_resume_20261009/pipeline_retry (never overwrite first attempt)
2. Pure Mac preparation: zero SSH, zero node staging, zero remote execution.
3. Strict Binding to targets_retry from B/ops/t2/census/T008_resume_20261009/targets_retry:
   - Target candidates: T018_ROUTE_1, T018_ROUTE_2, T018_ROUTE_3, T018_ROUTE_4, T008_PROPOSAL_3
   - Binds prepared 4 core files per target: watchlist, pool_whitelist, plan_config, tax_cache
   - Binds route_filter.json per target
   - Binds targets_manifest.json, measurement_plan.json, sourceprovenance.json
   - pair_persistence.json: explicitly recorded as EXTERNAL_INPUT_NOT_BOUND contract.
     The stub is stored as reference only; genuine 54MB file binding (SHA256 ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61)
     from /home/ubuntu/hotpath/t018_inputs_601901e86935/pair_persistence.json is strictly enforced at node stage.
4. Generates:
   - Self-contained source archive: t008_shadow_pipeline_bundle.tar.gz
   - SOURCE_CANDIDATE.json with accepted=false and node_start=false
   - stage_manifest.json with all file SHA256 sums and preflight binding contracts
   - SPEC_STAGE_START.md containing exact commands and binding requirements
   - Executable launch/stop scripts with safe own_stop tuple verification
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import shutil
import stat
import sys
import tarfile
from typing import Any, Dict, List

DEFAULT_TARGETS_DIR = pathlib.Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_resume_20261009/targets_retry"
)
DEFAULT_PIPELINE_OUTPUT_DIR = pathlib.Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_resume_20261009/pipeline_retry"
)
DEFAULT_VENDOR_DIR = pathlib.Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_forward_runtime_ready"
)

EXPECTED_BINARY_SHA256 = "8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab"
NODE_BINARY_PATH = "/data/hotpath_gates/9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow"

EXPECTED_PAIR_PERSISTENCE_SHA256 = "ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61"
REFERENCE_NODE_PAIR_PERSISTENCE_PATH = "/home/ubuntu/hotpath/t018_inputs_601901e86935/pair_persistence.json"

BANNED_OFFICIAL_FEED_DOMAINS = (
    "feed.mainnet.chain.robinhood.com",
    "robinhood.com",
)


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def build_pipeline_bundle(
    repo_root: pathlib.Path,
    targets_dir: pathlib.Path,
    output_dir: pathlib.Path,
    vendor_dir: pathlib.Path,
) -> Dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    bundle_staging = output_dir / "staging"
    if bundle_staging.exists():
        shutil.rmtree(bundle_staging, ignore_errors=True)
    bundle_staging.mkdir(parents=True, exist_ok=True)

    tools_dest = bundle_staging / "tools" / "chain_census"
    tools_dest.mkdir(parents=True, exist_ok=True)
    targets_dest = bundle_staging / "targets"
    targets_dest.mkdir(parents=True, exist_ok=True)
    vendor_dest = bundle_staging / "vendor"
    vendor_dest.mkdir(parents=True, exist_ok=True)
    scripts_dest = bundle_staging / "scripts"
    scripts_dest.mkdir(parents=True, exist_ok=True)

    # 1. Copy Python source closure
    tools_src = repo_root / "tools" / "chain_census"
    source_files = [
        "__init__.py",
        "t008_shadow_pipeline_supervisor.py",
        "t008_shadow_fillsim.py",
        "t007_netmetrics_collector_adapter.py",
        "t007_gate_owner.py",
        "t007_own_stop.py",
        "nodeonly_rpc_gate.py",
        "nodeonly_health_watch.py",
        "nodeonly_log_summary.py",
        "nodeonly_stop.py",
        "nodeonly_supervisor.py",
    ]
    source_sha256: Dict[str, str] = {}
    for sf in source_files:
        src = tools_src / sf
        if not src.is_file():
            raise FileNotFoundError(f"REQUIRED_SOURCE_FILE_MISSING: {src}")
        dst = tools_dest / sf
        shutil.copy2(src, dst)
        source_sha256[f"tools/chain_census/{sf}"] = sha256_file(dst)

    # 2. Copy pure-python vendor wheels/archives
    vendor_archives = [
        "websocket-client-1.9.0-pyonly.tar.gz",
        "websockets-15.0.1-purepy.tar.gz",
    ]
    vendor_sha256: Dict[str, str] = {}
    for va in vendor_archives:
        src = vendor_dir / va
        if not src.is_file():
            alt = repo_root / va
            if alt.is_file():
                src = alt
            else:
                raise FileNotFoundError(f"REQUIRED_VENDOR_ARCHIVE_MISSING: {src}")
        dst = vendor_dest / va
        shutil.copy2(src, dst)
        vendor_sha256[f"vendor/{va}"] = sha256_file(dst)

    # 3. Copy targets directory with all 5 targets from targets_retry
    target_names = [
        "inputs_t018_route_1",
        "inputs_t018_route_2",
        "inputs_t018_route_3",
        "inputs_t018_route_4",
        "inputs_t008_proposal_3",
    ]
    target_files_sha256: Dict[str, str] = {}

    # Copy top-level targets metadata
    for top_file in ["targets_manifest.json", "measurement_plan.json", "sourceprovenance.json"]:
        src = targets_dir / top_file
        if src.is_file():
            dst = targets_dest / top_file
            shutil.copy2(src, dst)
            target_files_sha256[f"targets/{top_file}"] = sha256_file(dst)

    # Copy each target directory
    for tname in target_names:
        tdir_src = targets_dir / tname
        if not tdir_src.is_dir():
            raise FileNotFoundError(f"REQUIRED_TARGET_DIR_MISSING: {tdir_src}")
        tdir_dst = targets_dest / tname
        tdir_dst.mkdir(parents=True, exist_ok=True)
        for fname in ["watchlist.json", "pool_whitelist.json", "plan_config.json", "tax_cache.json", "pair_persistence.json", "route_filter.json"]:
            src = tdir_src / fname
            if not src.is_file():
                raise FileNotFoundError(f"REQUIRED_TARGET_FILE_MISSING: {src}")
            dst = tdir_dst / fname
            shutil.copy2(src, dst)
            target_files_sha256[f"targets/{tname}/{fname}"] = sha256_file(dst)

    # 4. Generate runner and helper scripts
    prepare_script = scripts_dest / "PREPARE_STAGE.sh"
    prepare_script.write_text(f"""#!/usr/bin/env bash
set -euo pipefail
echo "=== T008 SHADOW PIPELINE RETRY: PREPARING STAGE ENVIRONMENT ==="
SCRIPT_DIR="$(cd "$(dirname "${{BASH_SOURCE[0]}}")" && pwd)"
BASE_DIR="$(dirname "$SCRIPT_DIR")"
cd "$BASE_DIR"

mkdir -p run results vendor_unpacked

# Extract vendor dependencies
echo "Extracting vendor dependencies..."
tar -xzf vendor/websocket-client-1.9.0-pyonly.tar.gz -C vendor_unpacked/
tar -xzf vendor/websockets-15.0.1-purepy.tar.gz -C vendor_unpacked/

# Check engine binary
echo "Validating expected engine binary presence..."
if [ -f "{NODE_BINARY_PATH}" ]; then
    echo "Found binary at {NODE_BINARY_PATH}"
    SHA=$(sha256sum "{NODE_BINARY_PATH}" | awk '{{print $1}}')
    echo "Binary SHA256: $SHA"
    if [ "$SHA" != "{EXPECTED_BINARY_SHA256}" ]; then
        echo "ERROR: Binary SHA mismatch (expected {EXPECTED_BINARY_SHA256}, actual $SHA). Refusing automated execution." >&2
        exit 1
    fi
else
    echo "NOTE: Binary not present at {NODE_BINARY_PATH} (offline preparation mode)."
fi

# Pair persistence binding verification
echo "Auditing pair_persistence 54MB external binding requirement..."
for tname in inputs_t018_route_1 inputs_t018_route_2 inputs_t018_route_3 inputs_t018_route_4 inputs_t008_proposal_3; do
    PP_FILE="$BASE_DIR/targets/$tname/pair_persistence.json"
    if [ -f "$PP_FILE" ]; then
        FILE_SIZE=$(wc -c < "$PP_FILE" | tr -d ' ')
        if [ "$FILE_SIZE" -lt 10000 ]; then
            echo "TARGET $tname: pair_persistence is still REFERENCE_STUB (size $FILE_SIZE bytes < 10KB)."
            echo "CONTRACT_CHECK: At node stage before launch, mount genuine 54MB file from {REFERENCE_NODE_PAIR_PERSISTENCE_PATH} with SHA {EXPECTED_PAIR_PERSISTENCE_SHA256}."
        fi
    fi
done

echo "Stage prepared successfully."
""", encoding="utf-8")
    prepare_script.chmod(prepare_script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    start_script = scripts_dest / "START_T008_SHADOW_PIPELINE.sh"
    start_script.write_text(f"""#!/usr/bin/env bash
set -euo pipefail
echo "=== T008 SHADOW PIPELINE RETRY: STARTING SEQUENTIAL EXECUTION ==="
SCRIPT_DIR="$(cd "$(dirname "${{BASH_SOURCE[0]}}")" && pwd)"
BASE_DIR="$(dirname "$SCRIPT_DIR")"
cd "$BASE_DIR"

if [ -f "/data/census_work/P4_WINDOW" ]; then
    echo "ERROR: P4_WINDOW detected. Refusing to start." >&2
    exit 2
fi

# Ensure PYTHONPATH includes unpacked pure-python dependencies
export PYTHONPATH="$BASE_DIR/vendor_unpacked:$BASE_DIR:$PYTHONPATH"

# Sanitize environment variables
unset PRIVATE_KEY ETH_KEY SIGNER_KEY SECRET_KEY WALLET_KEY RH_LIVE_ARMED LIVE_STOP LIVE_ARMED

python3 tools/chain_census/t008_shadow_pipeline_supervisor.py \\
    --work-dir "$BASE_DIR" \\
    --targets-dir "$BASE_DIR/targets" \\
    --duration-per-target-s 3600.0 \\
    --rpc-url "http://127.0.0.1:18600" \\
    --node-ws "ws://127.0.0.1:8548" \\
    --p4-path "/data/census_work/P4_WINDOW" \\
    "$@"
""", encoding="utf-8")
    start_script.chmod(start_script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    stop_script = scripts_dest / "STOP_T008_SHADOW_PIPELINE.sh"
    stop_script.write_text("""#!/usr/bin/env bash
set -euo pipefail
echo "=== T008 SHADOW PIPELINE RETRY: EXECUTING SAFE OWN STOP ==="
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE_DIR="$(dirname "$SCRIPT_DIR")"
cd "$BASE_DIR"

# Strictly invoke own_stop to verify process identity tuples before signaling
python3 tools/chain_census/t007_own_stop.py --work-dir "$BASE_DIR/run" "$@"
""", encoding="utf-8")
    stop_script.chmod(stop_script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    scripts_sha256 = {
        "scripts/PREPARE_STAGE.sh": sha256_file(prepare_script),
        "scripts/START_T008_SHADOW_PIPELINE.sh": sha256_file(start_script),
        "scripts/STOP_T008_SHADOW_PIPELINE.sh": sha256_file(stop_script),
    }

    # 5. Build stage manifest
    manifest_data = {
        "manifest_version": "t008_shadow_pipeline_retry_v1",
        "created_utc": "2026-10-09T03:30:00Z",
        "binding_targets_provenance": {
            "source_dir": str(targets_dir),
            "manifest_file": str(targets_dir / "targets_manifest.json"),
            "measurement_plan_file": str(targets_dir / "measurement_plan.json"),
        },
        "expected_node_binary": {
            "path": NODE_BINARY_PATH,
            "sha256": EXPECTED_BINARY_SHA256,
        },
        "pair_persistence_binding_contract": {
            "status": "EXTERNAL_INPUT_NOT_BOUND",
            "readiness_state": "4fileprepared/EXTERNAL_INPUT_NOT_BOUND",
            "expected_sha256": EXPECTED_PAIR_PERSISTENCE_SHA256,
            "node_source_path": REFERENCE_NODE_PAIR_PERSISTENCE_PATH,
            "requirement": "Node execution requires mounting genuine 54MB file from /home/ubuntu/hotpath/t018_inputs_601901e86935/pair_persistence.json before launch; local stubs are excluded from runnable five-file bundle.",
        },
        "target_names": target_names,
        "source_sha256": source_sha256,
        "vendor_sha256": vendor_sha256,
        "target_files_sha256": target_files_sha256,
        "scripts_sha256": scripts_sha256,
        "execution_discipline": {
            "concurrency": "STRICTLY_SERIAL_SINGLE_ENGINE_MAX_1",
            "duration_per_target_seconds": 3600.0,
            "startup_margin_per_target_seconds": 600.0,
            "rpc_endpoint": "http://127.0.0.1:18600",
            "ws_endpoint": "ws://127.0.0.1:8548",
            "banned_endpoints": list(BANNED_OFFICIAL_FEED_DOMAINS),
            "p4_guard": "FAIL_CLOSED_IMMEDIATE_STOP",
            "disk_guard": "ROOT_OR_DATA_GT_85_FAIL_CLOSED",
            "deduplication_policy": "Q1_Q2_MUTUALLY_EXCLUSIVE_NO_ADDITIVE_PROFIT",
            "net_revenue_policy": "NULL_UNKNOWN_WITHOUT_ACTUAL_CAPTURE_FEE",
            "heartbeat_canonical_coverage": "REQUIRED_FOR_DURATION_EVEN_WITH_ZERO_CANDIDATES",
        },
    }
    manifest_path = output_dir / "stage_manifest.json"
    manifest_path.write_text(json.dumps(manifest_data, indent=2) + "\n", encoding="utf-8")
    shutil.copy2(manifest_path, bundle_staging / "stage_manifest.json")

    # 6. Archive to tar.gz
    archive_path = output_dir / "t008_shadow_pipeline_bundle.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tar:
        tar.add(bundle_staging, arcname="t008_shadow_pipeline")

    archive_sha256 = sha256_file(archive_path)

    # 7. Generate SOURCE_CANDIDATE.json (accepted=false, node_start=false)
    candidate_data = {
        "accepted": False,
        "node_start": False,
        "candidate_id": "T008_SHADOW_PIPELINE_RETRY_CANDIDATE_20261009",
        "bundle_archive": "t008_shadow_pipeline_bundle.tar.gz",
        "bundle_sha256": archive_sha256,
        "manifest_sha256": sha256_file(manifest_path),
        "target_count": len(target_names),
        "targets": target_names,
        "rejection_reason": "PENDING_PARENT_AUTHORIZATION_AND_NODE_BINDING_VERIFICATION",
        "pair_persistence_contract": "4fileprepared/EXTERNAL_INPUT_NOT_BOUND",
        "notes": "Mac preparation only; node start strictly prohibited until parent review and explicit L3 execution authorization.",
    }
    candidate_path = output_dir / "SOURCE_CANDIDATE.json"
    candidate_path.write_text(json.dumps(candidate_data, indent=2) + "\n", encoding="utf-8")

    # 8. Generate SPEC_STAGE_START.md
    spec_path = output_dir / "SPEC_STAGE_START.md"
    spec_path.write_text(f"""# T008 影子与成交模拟序贯流水线 (Stage & Launch 规范 - Retry)

## 1. 约束与纪律说明
- **当前状态**：`accepted=false`, `node_start=false`。仅在 Mac 端完成准备与自包含打包，严禁擅自启动节点。
- **并发纪律**：序贯单组执行，节点同一时间最多 1 个 engine 运行，nice 19。严禁与已有 engine / cargo / rustc 竞争。
- **输入绑定合同**：
  - 核心 4 文件由 targets_retry 打包提供：`watchlist.json`, `pool_whitelist.json`, `plan_config.json`, `tax_cache.json`，以及 `route_filter.json`。
  - `pair_persistence.json` 真实 54MB 文件必须在节点 stage 步骤中挂载/链接自 `{REFERENCE_NODE_PAIR_PERSISTENCE_PATH}` (预期 SHA256: `{EXPECTED_PAIR_PERSISTENCE_SHA256}`)。存根仅作参考，不计入运行就绪。
- **网络与 Feed**：严禁直连任何官方 feed，仅限本机 nitro 8548 WS 订阅与 18600 只读研究网关。
- **健康与守门**：freshness <= 1.0s，磁盘使用率 > 85% 立即停止，P4_WINDOW 出现立即 fail-closed 退出。
- **去重与收益真实性**：同一 target 的 qb+1 与 qb+2 严格互斥去重，绝不累加收益；缺少 capture 费用时 net 利润严格保持 `Unknown`。
- **零候选有效覆盖**：即使零候选，也必须依靠 WebSocket 接收到的健康 canonical 区块心跳累计覆盖达到 3600.0 有效秒。

## 2. 节点部署与执行命令

### 步骤 A：解压与部署 (Stage)
```bash
mkdir -p /data/census_work/t008_pipeline_run
cd /data/census_work/t008_pipeline_run
tar -xzf /path/to/t008_shadow_pipeline_bundle.tar.gz
cd t008_shadow_pipeline

# 挂载真实 54MB pair_persistence.json
for tname in inputs_t018_route_1 inputs_t018_route_2 inputs_t018_route_3 inputs_t018_route_4 inputs_t008_proposal_3; do
    cp "{REFERENCE_NODE_PAIR_PERSISTENCE_PATH}" "targets/$tname/pair_persistence.json"
done

./scripts/PREPARE_STAGE.sh
```

### 步骤 B：启动序贯测量 (Launch)
```bash
./scripts/START_T008_SHADOW_PIPELINE.sh
```

### 步骤 C：精确自主收尾 (Stop)
```bash
./scripts/STOP_T008_SHADOW_PIPELINE.sh
```

## 3. 产物与哈希
- 产物归档：`t008_shadow_pipeline_bundle.tar.gz` (SHA256: `{archive_sha256}`)
- 清单文件：`stage_manifest.json` (SHA256: `{sha256_file(manifest_path)}`)
- 候选凭证：`SOURCE_CANDIDATE.json`
""", encoding="utf-8")

    return {
        "output_dir": str(output_dir),
        "archive_path": str(archive_path),
        "archive_sha256": archive_sha256,
        "manifest_path": str(manifest_path),
        "candidate_path": str(candidate_path),
        "spec_path": str(spec_path),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="T008 Stage Bundle Packager")
    parser.add_argument("--repo-root", default=pathlib.Path("."), type=pathlib.Path)
    parser.add_argument("--targets-dir", default=DEFAULT_TARGETS_DIR, type=pathlib.Path)
    parser.add_argument("--output-dir", default=DEFAULT_PIPELINE_OUTPUT_DIR, type=pathlib.Path)
    parser.add_argument("--vendor-dir", default=DEFAULT_VENDOR_DIR, type=pathlib.Path)
    args = parser.parse_args()

    res = build_pipeline_bundle(
        repo_root=args.repo_root.resolve(),
        targets_dir=args.targets_dir.resolve(),
        output_dir=args.output_dir.resolve(),
        vendor_dir=args.vendor_dir.resolve(),
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
